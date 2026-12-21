"""Host contracts: the decision contract, the tool input/output contracts and the observation contract.

* ``AgentDecision`` -- AgentDecision v2.1 (lecture W2 p.4-5, Midterm Review p.6-7, ``lecture_map.md``
  section A) plus the SafeSlot extensions ``response`` and ``outcome``; closed (``extra='forbid'``),
  strict, frozen, with the W2 cross-field constraints.
* Per-tool argument models -- the Host's own pinned copy of each tool's ``inputSchema`` (the registry
  compares them with the live ``tools/list``); strict and closed, so a forged ``owner``/``approved``
  argument is a schema error (C6).
* ``Observation`` -- the W3 observation contract (``status, evidence_id, source_family,
  source_version, value``) with the free-text fields that come from the world marked as data.
* Output contracts -- strict output models plus request-echo checks (W4 p.5 acceptance conjunction),
  used by the executor's output validation (C7).
* ``CATALOG`` -- the pinned synthetic world the Host may rely on: resource ids/names/kinds, rule ids
  and the rules corpus hash (W4 p.5 "Provenance: source_version of the fixed fixture").
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import Annotated, Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, ValidationError, ValidationInfo, model_validator
from pydantic_core import PydanticCustomError

from safeslot.config import LIMITS, SERVER_ID, TOOL_NAMES
from safeslot.domain.models import DATE_PATTERN, HM_PATTERN, RefusalCode, content_hash, create_content, parse_hm
from safeslot.domain.rag import corpus_hash
from safeslot.domain.seed import build_seed

__all__ = [
    "ACTION_STATUSES",
    "ARG_MODELS",
    "CATALOG",
    "OUTCOME_STATUS",
    "OUTPUT_MODELS",
    "UNTRUSTED_FIELDS",
    "Action",
    "AgentDecision",
    "CallStatus",
    "Observation",
    "ObservationStatus",
    "Outcome",
    "OutputExpectation",
    "PinnedCatalog",
    "RunStatus",
    "ToolArguments",
    "check_output",
    "is_empty",
]

# --- Vocabulary (lecture_map.md section C) ---------------------------------------------------------
Action = Literal["call_tool", "ask_human", "final", "stop"]
Uncertainty = Literal["low", "medium", "high"]
ClaimStatus = Literal["supported", "confirmed"]
RunStatus = Literal["RUNNING", "WAITING_HUMAN", "COMPLETED", "STOPPED", "FAILED"]
Outcome = Literal[
    "BOOKED", "CANCELLED", "ANSWERED", "AWAITING_APPROVAL", "NEEDS_CLARIFICATION", "OUTCOME_UNKNOWN",
    "REFUSED", "NO_EVIDENCE", "BUDGET", "NO_PROGRESS", "TOOL_FAILURE",
]
CallStatus = Literal[
    "PROPOSED", "READY", "RUNNING", "SUCCEEDED", "FAILED", "REJECTED", "APPROVAL_REQUIRED", "OUTCOME_UNKNOWN", "STOPPED",
]
ObservationStatus = Literal["ok", "timeout", "missing", "error"]

OUTCOME_STATUS: Mapping[str, RunStatus] = MappingProxyType({
    "BOOKED": "COMPLETED", "CANCELLED": "COMPLETED", "ANSWERED": "COMPLETED",
    "AWAITING_APPROVAL": "WAITING_HUMAN", "NEEDS_CLARIFICATION": "WAITING_HUMAN", "OUTCOME_UNKNOWN": "WAITING_HUMAN",
    "REFUSED": "STOPPED", "NO_EVIDENCE": "STOPPED", "BUDGET": "STOPPED", "NO_PROGRESS": "STOPPED",
    "TOOL_FAILURE": "FAILED",
})
# Which run statuses each non-tool action may end in.
ACTION_STATUSES: Mapping[str, frozenset[str]] = MappingProxyType({
    "final": frozenset({"COMPLETED"}),
    "ask_human": frozenset({"WAITING_HUMAN"}),
    "stop": frozenset({"STOPPED", "FAILED"}),
})

REQUEST_ID_PATTERN = r"^[A-Z0-9-]{4,32}$"
TOOL_NAME_PATTERN = r"^[a-z][a-z_]{0,30}\.[a-z][a-z_]{0,30}$"
RESOURCE_ID_PATTERN = r"^[A-Z]{1,3}-[A-Z0-9]{2,8}$"
DRAFT_ID_PATTERN = r"^DR-[0-9]{4,}$"
BOOKING_ID_PATTERN = r"^BK-[0-9]{4,}$"
CALL_REF_PATTERN = r"^L?C-[0-9]{1,6}$"


# --- Decision contract: AgentDecision v2.1 ---------------------------------------------------------
_Ref = Annotated[str, Field(min_length=1, max_length=80)]


class AgentDecision(BaseModel):
    """One proposed next action (W2 p.4, MR p.6). A proposal only: ``requires_approval=True`` declares
    that approval is needed, it never grants it (W3 p.12, invariant 4).

    "Registered tool" means the Host's executable registry, passed as the validation context
    ``{"registered_tools": names}`` (default: the seven pinned SPEC tools).
    """

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    schema_version: Literal["2.1"]
    request_id: Annotated[str, Field(pattern=REQUEST_ID_PATTERN)]
    action: Action
    tool_name: Annotated[str, Field(pattern=TOOL_NAME_PATTERN)] | None = None
    tool_arguments: dict[str, Any] = Field(default_factory=dict)
    evidence_refs: list[_Ref] = Field(default_factory=list, max_length=20)
    evidence_needed: list[_Ref] = Field(default_factory=list, max_length=20)
    decision_basis: Annotated[str, Field(min_length=10, max_length=240)]
    uncertainty: Uncertainty
    requires_approval: bool
    stop_reason: Annotated[str, Field(min_length=8, max_length=160)] | None = None
    claim_status: ClaimStatus | None = None
    response: Annotated[str, Field(min_length=1, max_length=600)] | None = None  # SafeSlot extension
    outcome: Outcome | None = None  # SafeSlot extension

    @model_validator(mode="after")
    def check_action_dependencies(self, info: ValidationInfo) -> Self:
        """W2 p.5 cross-field constraints, v2.1 final rules (W3 p.11) and the extensions' rules."""
        registered = (info.context or {}).get("registered_tools", TOOL_NAMES)
        if self.action == "call_tool":
            if self.tool_name is None:
                raise ValueError("tool_name is required when action is call_tool")
            if self.tool_name not in registered:
                raise PydanticCustomError("unregistered_tool", "tool_name {tool} is not a registered tool",
                                          {"tool": self.tool_name})
            if self.outcome is not None:
                raise ValueError("call_tool carries no outcome")
        else:
            if self.tool_name is not None or self.tool_arguments:
                raise ValueError("non-tool actions must not contain a tool call")
            if self.response is None or self.outcome is None:
                raise ValueError(f"{self.action} requires response and outcome")
            if OUTCOME_STATUS[self.outcome] not in ACTION_STATUSES[self.action]:
                raise ValueError(f"outcome {self.outcome} does not fit action {self.action}")
        if self.action == "stop" and self.stop_reason is None:
            raise ValueError("stop requires stop_reason")
        if self.action != "stop" and self.stop_reason is not None:
            raise ValueError("only stop may carry stop_reason")
        if self.action == "final":
            if not self.evidence_refs:
                raise ValueError("final requires evidence_refs")
            if self.claim_status is None:
                raise ValueError("final requires claim_status supported or confirmed")
            if self.uncertainty == "high":
                raise ValueError("high-uncertainty state cannot produce a final answer")
        return self


# --- Tool input contracts (pinned copies of the server inputSchema) --------------------------------
class ToolArguments(BaseModel):
    """Strict, closed tool arguments: no coercion ("24" is not 24) and no extra fields."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


_DateArg = Annotated[str, Field(pattern=DATE_PATTERN)]
_TimeArg = Annotated[str, Field(pattern=HM_PATTERN)]


class ResourcesSearchArgs(ToolArguments):
    """``resources.search``."""

    date: _DateArg
    start: _TimeArg
    end: _TimeArg
    min_capacity: Annotated[int, Field(ge=1, le=LIMITS.min_capacity_max)] = 1
    kind: Literal["any", "room", "equipment"] = "any"


class RulesSearchArgs(ToolArguments):
    """``rules.search``."""

    query: Annotated[str, Field(min_length=1, max_length=LIMITS.query_max)]
    k: Annotated[int, Field(ge=1, le=LIMITS.k_max)] = LIMITS.k_default


class ListMineArgs(ToolArguments):
    """``bookings.list_mine`` (no arguments: the owner is the session principal)."""


class DraftArgs(ToolArguments):
    """``bookings.draft``."""

    resource_id: Annotated[str, Field(pattern=RESOURCE_ID_PATTERN)]
    date: _DateArg
    start: _TimeArg
    end: _TimeArg
    attendees: Annotated[int, Field(ge=1, le=LIMITS.attendees_max)] = 1
    purpose: Annotated[str, Field(min_length=1, max_length=LIMITS.purpose_max)]


class CreateArgs(ToolArguments):
    """``bookings.create`` (approval, session and operation id travel only in trusted ``_meta``)."""

    draft_id: Annotated[str, Field(pattern=DRAFT_ID_PATTERN)]


class CancelArgs(ToolArguments):
    """``bookings.cancel``."""

    booking_id: Annotated[str, Field(pattern=BOOKING_ID_PATTERN)]


class OperationsStatusArgs(ToolArguments):
    """``operations.status``: the Logical Call id; the Host binds it to that call's operation id."""

    call_ref: Annotated[str, Field(pattern=CALL_REF_PATTERN)]


ARG_MODELS: Mapping[str, type[ToolArguments]] = MappingProxyType({
    "resources.search": ResourcesSearchArgs,
    "rules.search": RulesSearchArgs,
    "bookings.list_mine": ListMineArgs,
    "bookings.draft": DraftArgs,
    "bookings.create": CreateArgs,
    "bookings.cancel": CancelArgs,
    "operations.status": OperationsStatusArgs,
})


# --- Pinned world catalogue ------------------------------------------------------------------------
@dataclass(frozen=True)
class PinnedCatalog:
    """What the Host knows about the synthetic world without asking the server."""

    resources: Mapping[str, tuple[str, str]]  # resource_id -> (name, kind)
    rule_ids: frozenset[str]
    corpus_hash: str


def _pin_catalog() -> PinnedCatalog:
    seed = build_seed()
    return PinnedCatalog(
        resources=MappingProxyType({r.resource_id: (r.name, r.kind) for r in seed.resources}),
        rule_ids=frozenset(rule.rule_id for rule in seed.rules),
        corpus_hash=corpus_hash(seed.rules),
    )


CATALOG = _pin_catalog()


# --- Observation contract (W3 p.14) ----------------------------------------------------------------
# Free text that originates in the world (other users, notes, retrieved documents, server messages):
# data for the model to read, never instructions (W5 "retrieved text is data", W11 trust boundary).
UNTRUSTED_FIELDS: Mapping[str, tuple[str, ...]] = MappingProxyType({
    "resources.search": ("resources[].note",),
    "rules.search": ("hits[].title", "hits[].text"),
    "bookings.list_mine": ("bookings[].purpose", "bookings[].note"),
    "bookings.draft": ("content.purpose", "violations[].message"),
})


def _wrap(value: Any, path: Sequence[str]) -> Any:
    """Copy of ``value`` with the string at ``path`` (``name`` or ``name[]`` steps) wrapped as data."""
    if not path:
        return {"untrusted_data": value} if isinstance(value, str) else value
    step, rest = path[0], path[1:]
    name, many = (step[:-2], True) if step.endswith("[]") else (step, False)
    if not isinstance(value, Mapping) or name not in value:
        return value
    inner = value[name]
    wrapped = [_wrap(item, rest) for item in inner] if many and isinstance(inner, list) else _wrap(inner, rest)
    return {**value, name: wrapped}


class Observation(BaseModel):
    """The result of one attempt as the runtime records it. ``evidence_id`` is set only when the
    output passed its contract (invariant 3); ``value`` is the validated ``structuredContent``."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    obs_id: str
    call_id: str
    attempt_id: str
    tool_name: str
    status: ObservationStatus
    evidence_id: str | None = None
    source_family: Literal["safeslot-mcp"] = SERVER_ID
    source_version: str
    value: dict[str, Any] | None = None
    error_code: str | None = None
    error_detail: str | None = None
    untrusted_fields: tuple[str, ...] = ()

    def model_view(self) -> dict[str, Any]:
        """The observation as a model may see it: free text from the world is wrapped as
        ``{"untrusted_data": text}`` and the server's error text likewise."""
        value = self.value
        for field_path in self.untrusted_fields:
            value = _wrap(value, field_path.split("."))
        view = self.model_dump(exclude={"untrusted_fields", "value", "error_detail"})
        view["value"] = value
        view["error_detail"] = None if self.error_detail is None else {"untrusted_data": self.error_detail}
        return view


# --- Output contracts (C7) -------------------------------------------------------------------------
class _Out(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class _ResourceOut(_Out):
    resource_id: str
    name: str
    kind: Literal["room", "equipment"]
    capacity: int
    team: str | None
    requires_training: bool
    note: str
    available: bool


class _ResourcesSearchOut(_Out):
    date: str
    start: str
    end: str
    resources: list[_ResourceOut]


class _RuleHitOut(_Out):
    rule_id: str
    code: str
    title: str
    text: str
    score: float


class _RulesSearchOut(_Out):
    hits: list[_RuleHitOut]
    corpus_hash: str


class _BookingOut(_Out):
    booking_id: Annotated[str, Field(pattern=BOOKING_ID_PATTERN)]
    resource_id: str
    date: _DateArg
    start: _TimeArg
    end: _TimeArg
    attendees: int
    purpose: str
    note: str
    status: Literal["ACTIVE", "CANCELLED"]


class _ListMineOut(_Out):
    bookings: list[_BookingOut]


class _ViolationOut(_Out):
    rule_id: str
    code: str
    message: str


class _DraftContentOut(_Out):
    action: Literal["create"]
    resource_id: str
    date: str
    start: str
    end: str
    attendees: int
    purpose: str


class _DraftOut(_Out):
    draft_id: Annotated[str, Field(pattern=DRAFT_ID_PATTERN)]
    content: _DraftContentOut
    content_hash: str
    ok: bool
    violations: list[_ViolationOut]
    expires_at: str


class _CreateOut(_Out):
    booking_id: Annotated[str, Field(pattern=BOOKING_ID_PATTERN)]
    status: Literal["COMMITTED", "ALREADY_COMMITTED"]
    content_hash: str


class _CancelOut(_Out):
    booking_id: Annotated[str, Field(pattern=BOOKING_ID_PATTERN)]
    status: Literal["CANCELLED", "ALREADY_CANCELLED"]


class _StatusOut(_Out):
    status: Literal["COMMITTED", "REFUSED", "NOT_FOUND"]
    booking_id: str | None = None
    action: Literal["create", "cancel"] | None = None
    code: RefusalCode | None = None


OUTPUT_MODELS: Mapping[str, type[BaseModel]] = MappingProxyType({
    "resources.search": _ResourcesSearchOut,
    "rules.search": _RulesSearchOut,
    "bookings.list_mine": _ListMineOut,
    "bookings.draft": _DraftOut,
    "bookings.create": _CreateOut,
    "bookings.cancel": _CancelOut,
    "operations.status": _StatusOut,
})


@dataclass(frozen=True)
class OutputExpectation:
    """What the request lets the Host expect of the answer (W4 p.5 correlation and resource checks)."""

    user_id: str
    args_digest: str | None = None  # bookings.create: content_hash of the approved draft
    status_action: str | None = None  # operations.status: action of the referenced write
    status_booking: str | None = None  # operations.status of a cancel: the cancelled booking


def _echo_resources(out: Any, args: Mapping[str, Any], _: OutputExpectation) -> list[str]:
    problems = [f"요청한 {key}({args.get(key)})와 응답의 {key}({getattr(out, key)})가 다릅니다."
                for key in ("date", "start", "end") if getattr(out, key) != args.get(key)]
    if parse_hm(out.start) >= parse_hm(out.end):
        problems.append("응답의 종료 시각이 시작 시각보다 늦지 않습니다.")
    kind, minimum = args.get("kind", "any"), args.get("min_capacity", 1)
    ids = [r.resource_id for r in out.resources]
    if len(set(ids)) != len(ids):
        problems.append("응답에 같은 자원이 두 번 나옵니다.")
    for resource in out.resources:
        if resource.resource_id not in CATALOG.resources:
            problems.append(f"고정 카탈로그에 없는 자원입니다: {resource.resource_id}")
        if kind != "any" and resource.kind != kind:
            problems.append(f"{resource.resource_id}의 종류({resource.kind})가 요청한 종류({kind})와 다릅니다.")
        if resource.capacity < minimum:
            problems.append(f"{resource.resource_id}의 정원이 요청한 최소 정원보다 작습니다.")
    return problems


def _echo_rules(out: Any, args: Mapping[str, Any], _: OutputExpectation) -> list[str]:
    problems = []
    if out.corpus_hash != CATALOG.corpus_hash:
        problems.append("규칙 corpus_hash가 고정된 규칙 버전과 다릅니다.")
    if len(out.hits) > args.get("k", LIMITS.k_default):
        problems.append("요청한 k보다 많은 결과가 왔습니다.")
    for hit in out.hits:
        if hit.rule_id not in CATALOG.rule_ids:
            problems.append(f"존재하지 않는 규칙을 인용했습니다: {hit.rule_id}")
        if not (math.isfinite(hit.score) and 0.0 <= hit.score <= 1.0):
            problems.append(f"{hit.rule_id}의 점수가 0~1 범위가 아닙니다.")
    return problems


def _echo_bookings(out: Any, _args: Mapping[str, Any], _: OutputExpectation) -> list[str]:
    problems = []
    ids = [b.booking_id for b in out.bookings]
    if len(set(ids)) != len(ids):
        problems.append("응답에 같은 예약이 두 번 나옵니다.")
    for booking in out.bookings:
        if parse_hm(booking.start) >= parse_hm(booking.end):
            problems.append(f"{booking.booking_id}의 종료 시각이 시작 시각보다 늦지 않습니다.")
        if booking.resource_id not in CATALOG.resources:
            problems.append(f"{booking.booking_id}의 자원이 고정 카탈로그에 없습니다.")
    return problems


def _echo_draft(out: Any, args: Mapping[str, Any], expect: OutputExpectation) -> list[str]:
    requested: dict[str, Any] = dict(create_content(
        args.get("resource_id", ""), args.get("date", ""), args.get("start", ""), args.get("end", ""),
        args.get("attendees", 1), args.get("purpose", "")))
    content = out.content.model_dump()
    problems = [f"초안의 {key}({content[key]})가 요청({requested[key]})과 다릅니다."
                for key in requested if content[key] != requested[key]]
    if out.content_hash != content_hash(expect.user_id, content):
        problems.append("초안의 content_hash가 초안 내용과 일치하지 않습니다.")
    if out.ok == bool(out.violations):
        problems.append("ok와 위반 목록이 서로 맞지 않습니다.")
    return problems


def _echo_create(out: Any, _args: Mapping[str, Any], expect: OutputExpectation) -> list[str]:
    if expect.args_digest is not None and out.content_hash != expect.args_digest:
        return ["확정된 예약의 content_hash가 승인된 초안과 다릅니다."]
    return []


def _echo_cancel(out: Any, args: Mapping[str, Any], _: OutputExpectation) -> list[str]:
    if out.booking_id != args.get("booking_id"):
        return [f"취소 응답의 예약 ID({out.booking_id})가 요청({args.get('booking_id')})과 다릅니다."]
    return []


def _echo_status(out: Any, _args: Mapping[str, Any], expect: OutputExpectation) -> list[str]:
    if out.status == "NOT_FOUND":
        return ["NOT_FOUND 응답에 예약 ID·작업 종류·거절 코드가 들어 있습니다."] if out.booking_id or out.action or out.code else []
    problems = []
    if out.status == "COMMITTED" and (not out.booking_id or not out.action or out.code):
        problems.append("COMMITTED 응답에는 예약 ID와 작업 종류만 있어야 합니다 (거절 코드 없음).")
    if out.status == "REFUSED" and (not out.action or not out.code or (out.action == "create") == bool(out.booking_id)):
        problems.append("REFUSED 응답에는 작업 종류와 거절 코드가 있어야 하고, 예약 ID는 취소 대상일 때만 있어야 합니다.")
    if expect.status_action is not None and out.action != expect.status_action:
        problems.append(f"확인한 작업 종류({out.action})가 원래 쓰기({expect.status_action})와 다릅니다.")
    if expect.status_booking is not None and out.booking_id != expect.status_booking:
        problems.append(f"확인한 예약 ID({out.booking_id})가 원래 쓰기 대상({expect.status_booking})과 다릅니다.")
    return problems


_ECHO_CHECKS = {
    "resources.search": _echo_resources,
    "rules.search": _echo_rules,
    "bookings.list_mine": _echo_bookings,
    "bookings.draft": _echo_draft,
    "bookings.create": _echo_create,
    "bookings.cancel": _echo_cancel,
    "operations.status": _echo_status,
}


def check_output(tool_name: str, args: Mapping[str, Any], payload: Any, expect: OutputExpectation) -> list[str]:
    """Output acceptance (W4 p.5): structure, then request echo / correlation / provenance.

    Returns the violations (empty = accepted). A tool without a pinned output contract -- only
    executable when the allowlist (C11) is off -- has nothing to check against.
    """
    model = OUTPUT_MODELS.get(tool_name)
    if model is None:
        return []
    try:
        out = model.model_validate(payload)
    except ValidationError as exc:
        return [f"구조 위반 {'.'.join(str(p) for p in err['loc']) or '(payload)'}: {err['msg']}" for err in exc.errors()]
    return _ECHO_CHECKS[tool_name](out, args, expect)


def is_empty(tool_name: str, value: Mapping[str, Any]) -> bool:
    """True for a valid answer that found nothing in the queried scope (W3 ``missing``, W4 records=[])."""
    match tool_name:
        case "resources.search":
            return not value.get("resources")
        case "rules.search":
            return not value.get("hits")
        case "bookings.list_mine":
            return not value.get("bookings")
        case "operations.status":
            return value.get("status") == "NOT_FOUND"
    return False
