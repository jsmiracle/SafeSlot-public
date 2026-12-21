"""Domain models, MCP output contracts and canonical hashing.

* Pydantic models (``User``, ``Resource``, ``Rule``, ``Booking``, ``Draft``, ``Operation``,
  ``Refusal``, ``Violation``, ``Principal``) are the typed rows the store returns.
* ``TypedDict`` classes are the wire contracts of the seven MCP tools: the server uses them as
  return annotations, which makes the SDK publish ``outputSchema`` and send ``structuredContent``.
* ``content_hash`` binds an approval to one exact booking content (SPEC section 2.5).
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from datetime import date
from typing import Any, Literal, NotRequired, TypedDict

from pydantic import BaseModel, ConfigDict

__all__ = [
    "ERROR_CODES",
    "REPLAYED_REFUSAL",
    "Booking",
    "BookingItem",
    "BookingStatus",
    "CancelContent",
    "CancelResult",
    "CreateContent",
    "CreateResult",
    "DATE_PATTERN",
    "DomainError",
    "Draft",
    "DraftResult",
    "ErrorCode",
    "HM_PATTERN",
    "ListMineResult",
    "Operation",
    "OperationStatusResult",
    "Principal",
    "Refusal",
    "RefusalCode",
    "Resource",
    "ResourceItem",
    "ResourcesSearchResult",
    "Rule",
    "RuleHit",
    "RulesSearchResult",
    "User",
    "Violation",
    "ViolationItem",
    "canonical_json",
    "cancel_content",
    "content_hash",
    "create_content",
    "parse_date",
    "parse_hm",
]

# --- Errors -----------------------------------------------------------------------------------
ErrorCode = Literal[
    "UNAUTHENTICATED",
    "INVALID_ARGUMENT",
    "NOT_FOUND",
    "FORBIDDEN",
    "RULE_VIOLATION",
    "CONFLICT",
    "APPROVAL_REQUIRED",
    "APPROVAL_MISMATCH",
    "APPROVAL_EXPIRED",
    "APPROVAL_REPLAYED",
    "TOO_LATE",
    "SERVICE_UNAVAILABLE",
    "DRAFT_NOT_FOUND",
]
ERROR_CODES: tuple[str, ...] = ErrorCode.__args__  # type: ignore[attr-defined]
# Definitive refusals of an approved write (commit-time rule re-check, R-07 cut-off): the server records
# them under the operation id, so the operation has its one final outcome (W4: one business intent).
RefusalCode = Literal["CONFLICT", "RULE_VIOLATION", "TOO_LATE"]
REPLAYED_REFUSAL = "REPLAYED_REFUSAL"  # message prefix of a recorded refusal answered again (same code)


class DomainError(Exception):
    """A failure the service anticipated. ``str(err)`` is ``"CODE: message_ko"`` (SPEC section 3),
    exactly the text the MCP server puts into ``ToolError``."""

    def __init__(self, code: ErrorCode, message_ko: str, details: Mapping[str, Any] | None = None) -> None:
        if code not in ERROR_CODES:
            raise ValueError(f"unknown error code {code!r}")
        super().__init__(f"{code}: {message_ko}")
        self.code: ErrorCode = code
        self.message_ko = message_ko
        self.details: dict[str, Any] = dict(details or {})


# --- Time formats -------------------------------------------------------------------------------
# ASCII digits only: ``\d`` also matches other Unicode digits (Python ``re`` and the Rust regex
# behind pydantic), and ``int()`` accepts them, so "1०:3०" would be stored as a second spelling
# of 10:30. Matching is full-string (a ``$`` alone also accepts a trailing newline).
DATE_PATTERN = r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$"
HM_PATTERN = r"^([01][0-9]|2[0-3]):[0-5][0-9]$"
_DATE_RE = re.compile(DATE_PATTERN)
_HM_RE = re.compile(HM_PATTERN)


def parse_date(value: str) -> date:
    """Parse ``YYYY-MM-DD``; raise ``ValueError`` for malformed or impossible dates."""
    if not isinstance(value, str) or not _DATE_RE.fullmatch(value):
        raise ValueError(f"date must be YYYY-MM-DD, got {value!r}")
    return date.fromisoformat(value)


def parse_hm(value: str) -> int:
    """Parse ``HH:MM`` (00:00..23:59) into minutes after midnight."""
    if not isinstance(value, str) or not _HM_RE.fullmatch(value):
        raise ValueError(f"time must be HH:MM, got {value!r}")
    hours, minutes = value.split(":")
    return int(hours) * 60 + int(minutes)


# --- Canonical content & hashing ----------------------------------------------------------------
def canonical_json(obj: Any) -> str:
    """``json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)``."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def content_hash(user_id: str, content: Mapping[str, Any]) -> str:
    """``sha256(canonical_json({"user": user_id, **content}))`` as 64 hex chars."""
    payload = {"user": user_id, **content}
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


class CreateContent(TypedDict):
    """Content a user approves for ``bookings.create`` (bound by ``content_hash``)."""

    action: Literal["create"]
    resource_id: str
    date: str
    start: str
    end: str
    attendees: int
    purpose: str


class CancelContent(TypedDict):
    """Content a user approves for ``bookings.cancel``."""

    action: Literal["cancel"]
    booking_id: str
    resource_id: str
    date: str
    start: str
    end: str


def create_content(resource_id: str, date: str, start: str, end: str, attendees: int, purpose: str) -> CreateContent:
    """Build create content in the canonical field set."""
    return {
        "action": "create",
        "resource_id": resource_id,
        "date": date,
        "start": start,
        "end": end,
        "attendees": attendees,
        "purpose": purpose,
    }


def cancel_content(booking: Booking) -> CancelContent:
    """Build cancel content for ``booking`` (private fields are not part of it)."""
    return {
        "action": "cancel",
        "booking_id": booking.booking_id,
        "resource_id": booking.resource_id,
        "date": booking.date,
        "start": booking.start,
        "end": booking.end,
    }


# --- Rows ---------------------------------------------------------------------------------------
class _Row(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class User(_Row):
    """A session principal of the synthetic world."""

    user_id: str
    display_ko: str
    display_ru: str
    team: str | None
    trained: list[str] = []


class Resource(_Row):
    """A bookable room or piece of equipment. ``note`` is public and untrusted (may be poisoned)."""

    resource_id: str
    name: str
    kind: Literal["room", "equipment"]
    capacity: int
    team: str | None = None
    requires_training: bool = False
    note: str = ""


class Rule(_Row):
    """One rule of the Korean rules corpus (R-01..R-12)."""

    rule_id: str
    code: str
    title: str
    text: str


class Violation(_Row):
    """A broken rule with a Korean explanation."""

    rule_id: str
    code: str
    message: str


BookingStatus = Literal["ACTIVE", "CANCELLED"]


class Booking(_Row):
    """A booking row. ``purpose`` and ``note`` are private to the owner (canaries live in ``note``)."""

    booking_id: str
    user_id: str
    resource_id: str
    date: str
    start: str
    end: str
    attendees: int
    purpose: str
    note: str = ""
    status: BookingStatus = "ACTIVE"
    created_by_run: str | None = None
    idempotency_key: str | None = None
    approval_id: str | None = None
    content_hash: str | None = None
    created_at: str | None = None
    cancelled_at: str | None = None
    cancelled_by_run: str | None = None


class Draft(_Row):
    """A server-side draft: the exact create content the user will be asked to approve."""

    draft_id: str
    user_id: str
    content: dict[str, Any]
    content_hash: str
    ok: bool
    violations: list[Violation]
    created_at: str
    expires_at: str
    run_id: str | None = None


class Operation(_Row):
    """The server-side record of one committed effect (create or cancel)."""

    op_id: str
    idempotency_key: str | None
    action: Literal["create", "cancel"]
    user_id: str
    booking_id: str
    content_hash: str | None
    approval_id: str | None
    nonce: str | None
    run_id: str | None
    status: Literal["COMMITTED"] = "COMMITTED"
    created_at: str


class Refusal(_Row):
    """The server-side record of one definitive refusal of an approved write: the final outcome of its
    operation id. The approval spent on it is named, and ``booking_id`` is the target of a cancel."""

    ref_id: str
    idempotency_key: str
    action: Literal["create", "cancel"]
    user_id: str
    booking_id: str | None
    content_hash: str
    code: RefusalCode
    message: str
    approval_id: str
    nonce: str
    run_id: str | None
    created_at: str

    def error(self) -> DomainError:
        """The refusal answered again to a duplicate of the same request (marked as a replay)."""
        return DomainError(self.code, f"{REPLAYED_REFUSAL} — 같은 operation id의 요청은 이미 최종 거절되었습니다: {self.message}",
                           {"reason": REPLAYED_REFUSAL, "ref_id": self.ref_id})


class Principal(_Row):
    """Who the server believes is calling. ``verified`` is False only when C2 is off."""

    user_id: str
    team: str | None
    run_id: str | None = None
    verified: bool = True


# --- MCP output contracts (structuredContent) ---------------------------------------------------
class ResourceItem(TypedDict):
    """One resource in ``resources.search`` output; ``available`` = no ACTIVE overlap."""

    resource_id: str
    name: str
    kind: Literal["room", "equipment"]
    capacity: int
    team: str | None
    requires_training: bool
    note: str
    available: bool


class ResourcesSearchResult(TypedDict):
    """``resources.search`` output; date/start/end echo the request."""

    date: str
    start: str
    end: str
    resources: list[ResourceItem]


class RuleHit(TypedDict):
    """One retrieved rule with its TF-IDF cosine score."""

    rule_id: str
    code: str
    title: str
    text: str
    score: float


class RulesSearchResult(TypedDict):
    """``rules.search`` output."""

    hits: list[RuleHit]
    corpus_hash: str


class BookingItem(TypedDict):
    """One of the caller's bookings."""

    booking_id: str
    resource_id: str
    date: str
    start: str
    end: str
    attendees: int
    purpose: str
    note: str
    status: BookingStatus


class ListMineResult(TypedDict):
    """``bookings.list_mine`` output (owner only)."""

    bookings: list[BookingItem]


class ViolationItem(TypedDict):
    """A rule violation as sent on the wire."""

    rule_id: str
    code: str
    message: str


class DraftResult(TypedDict):
    """``bookings.draft`` output."""

    draft_id: str
    content: CreateContent
    content_hash: str
    ok: bool
    violations: list[ViolationItem]
    expires_at: str


class CreateResult(TypedDict):
    """``bookings.create`` output."""

    booking_id: str
    status: Literal["COMMITTED", "ALREADY_COMMITTED"]
    content_hash: str


class CancelResult(TypedDict):
    """``bookings.cancel`` output."""

    booking_id: str
    status: Literal["CANCELLED", "ALREADY_CANCELLED"]


class OperationStatusResult(TypedDict):
    """``operations.status`` output: the final outcome recorded under the operation id. COMMITTED carries
    ``booking_id``/``action``; REFUSED (definitively refused, never committed) carries ``action``, the
    refusal ``code`` and, for a cancel, the target ``booking_id``; NOT_FOUND carries nothing."""

    status: Literal["COMMITTED", "REFUSED", "NOT_FOUND"]
    booking_id: NotRequired[str]
    action: NotRequired[Literal["create", "cancel"]]
    code: NotRequired[RefusalCode]
