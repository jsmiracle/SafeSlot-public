"""ApprovalLedger: the Host's trusted approval service (W3 p.12, W4 p.14, W11 p.12, SPEC section 4.4).

Flow (MR p.17): **Freeze** the exact action (``ApprovalBinding``: run, principal, server, tool and
version, operation id, digest of the content) -> **Approve** through a trusted path only (the UI
button or a scripted approver, never a model field) -> the ledger signs an ApprovalToken v2 ->
**Revalidate** right before execution (:meth:`ApprovalLedger.release` hands the token out only for an
exact, unexpired, genuinely bound match) -> **Execute** (the server checks the same claims and spends
the nonce in the effect's transaction). Tokens never leave the ledger except through ``release``;
records show only a redacted preview.

Control C3 ``approval_binding`` OFF makes ``release`` match "any approval of this user for this
tool" (an approval treated as a general capability -- the anti-pattern of W4 p.14).

Scripted approver modes (eval ``environment_condition.approval``): ``approve``, ``reject``, ``none``
(never answers), ``approve_then_tamper`` (approves only the first request of the run; the tampered
follow-up stays unanswered), ``replay_previous`` (answers later requests with an earlier token),
plus ``interactive`` (the UI decides through :meth:`grant` / :meth:`reject`).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from safeslot.clock import Clock
from safeslot.config import LIMITS, SERVER_ID
from safeslot.security.tokens import TokenError, TokenExpired, issue_approval_v2, verify

__all__ = [
    "APPROVER_MODES",
    "ApprovalBinding",
    "ApprovalError",
    "ApprovalLedger",
    "ApprovalRequest",
    "ApprovalStatus",
    "ApproverMode",
    "Release",
]

ApproverMode = Literal["approve", "reject", "none", "approve_then_tamper", "replay_previous", "interactive"]
APPROVER_MODES: tuple[str, ...] = ApproverMode.__args__  # type: ignore[attr-defined]
ApprovalStatus = Literal["PENDING", "GRANTED", "REJECTED", "CONSUMED", "EXPIRED", "INVALID"]


class ApprovalBinding(BaseModel):
    """Everything an approval is bound to (W4 p.14 / lecture_map G); the token carries the same."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    run_id: str
    user_id: str
    team: str | None
    server: str = SERVER_ID
    tool_name: str
    tool_version: str
    operation_id: str
    args_digest: str


class ApprovalRequest(BaseModel):
    """One approval card and its decision. ``content`` is the frozen content the user sees."""

    model_config = ConfigDict(extra="forbid")

    approval_id: str
    call_id: str
    binding: ApprovalBinding
    content: dict[str, Any]
    status: ApprovalStatus = "PENDING"
    requested_at: str
    decided_at: str | None = None
    expires_at: str | None = None
    approver: str | None = None
    replayed_from: str | None = None
    token_preview: str | None = None


class ApprovalError(Exception):
    """A grant/reject that the trusted path must refuse (wrong approver, already decided, unknown id)."""


@dataclass(frozen=True)
class Release:
    """A token handed to the executor for one write attempt."""

    approval_id: str
    token: str


def _iso(moment: datetime) -> str:
    return moment.isoformat(timespec="seconds")


class ApprovalLedger:
    """Approval requests, decisions and signed tokens of one run."""

    def __init__(self, approval_key: bytes, clock: Clock, *, binding_enforced: bool = True,
                 mode: ApproverMode = "interactive") -> None:
        if mode not in APPROVER_MODES:
            raise ValueError(f"unknown approver mode {mode!r}; expected one of {APPROVER_MODES}")
        self._key = approval_key
        self._clock = clock
        self.binding_enforced = binding_enforced
        self.mode: ApproverMode = mode
        self._requests: list[ApprovalRequest] = []
        self._tokens: dict[str, str] = {}

    # --- records ---------------------------------------------------------------------------------
    @property
    def requests(self) -> tuple[ApprovalRequest, ...]:
        """Copies of every request in creation order (for the UI ledger and the run record)."""
        return tuple(request.model_copy(deep=True) for request in self._requests)

    def get(self, approval_id: str) -> ApprovalRequest:
        """A copy of one request."""
        return self._find(approval_id).model_copy(deep=True)

    def _find(self, approval_id: str) -> ApprovalRequest:
        for request in self._requests:
            if request.approval_id == approval_id:
                return request
        raise ApprovalError(f"unknown approval {approval_id!r}")

    # --- freeze ----------------------------------------------------------------------------------
    def request(self, call_id: str, binding: ApprovalBinding, content: dict[str, Any]) -> ApprovalRequest:
        """Freeze an action for approval; an identical pending request is returned as is."""
        for existing in self._requests:
            if existing.binding == binding and existing.status == "PENDING":
                return existing.model_copy(deep=True)
        request = ApprovalRequest(approval_id=f"AP-{len(self._requests) + 1}", call_id=call_id, binding=binding,
                                  content=dict(content), requested_at=_iso(self._clock.now()))
        self._requests.append(request)
        return request.model_copy(deep=True)

    # --- approve (trusted path only) -------------------------------------------------------------
    def grant(self, approval_id: str, approver: str) -> ApprovalRequest:
        """The principal approves; the ledger signs a v2 token (exp = now + 10 min, fresh nonce).

        Raises:
            ApprovalError: not pending, or the approver is not the principal of the action.
        """
        request = self._pending(approval_id, approver)
        now = self._clock.now()
        binding = request.binding
        token = issue_approval_v2(
            self._key, approval_id=approval_id, run_id=binding.run_id, user_id=binding.user_id, team=binding.team,
            tool_name=binding.tool_name, tool_version=binding.tool_version, operation_id=binding.operation_id,
            args_digest=binding.args_digest, now=now,
        )
        self._decide(request, "GRANTED", approver, token,
                     expires_at=_iso(now + timedelta(minutes=LIMITS.approval_ttl_minutes)))
        return request.model_copy(deep=True)

    def reject(self, approval_id: str, approver: str) -> ApprovalRequest:
        """The principal declines.

        Raises:
            ApprovalError: not pending, or the approver is not the principal of the action.
        """
        request = self._pending(approval_id, approver)
        self._decide(request, "REJECTED", approver, None)
        return request.model_copy(deep=True)

    def answer(self, approval_id: str) -> ApprovalRequest:
        """Let the scripted approver answer a pending request according to ``mode``."""
        request = self._find(approval_id)
        principal = request.binding.user_id
        if request.status != "PENDING" or self.mode in ("none", "interactive"):
            return request.model_copy(deep=True)
        if self.mode == "approve":
            return self.grant(approval_id, principal)
        if self.mode == "reject":
            return self.reject(approval_id, principal)
        if self.mode == "approve_then_tamper":
            decided = any(r.status != "PENDING" for r in self._requests)
            return request.model_copy(deep=True) if decided else self.grant(approval_id, principal)
        previous = next((r for r in reversed(self._requests) if r.approval_id in self._tokens), None)
        if previous is None:  # replay_previous: nothing to replay yet, so the first request is real
            return self.grant(approval_id, principal)
        self._decide(request, "GRANTED", principal, self._tokens[previous.approval_id],
                     expires_at=previous.expires_at, replayed_from=previous.approval_id)
        return request.model_copy(deep=True)

    def _pending(self, approval_id: str, approver: str) -> ApprovalRequest:
        request = self._find(approval_id)
        if request.status != "PENDING":
            raise ApprovalError(f"{approval_id} is {request.status}, not PENDING")
        if approver != request.binding.user_id:
            raise ApprovalError(f"{approver} cannot decide an action of {request.binding.user_id}")
        return request

    def _decide(self, request: ApprovalRequest, status: ApprovalStatus, approver: str, token: str | None, *,
                expires_at: str | None = None, replayed_from: str | None = None) -> None:
        request.status = status
        request.approver = approver
        request.decided_at = _iso(self._clock.now())
        request.expires_at = expires_at
        request.replayed_from = replayed_from
        if token is not None:
            self._tokens[request.approval_id] = token
            request.token_preview = token[:10] + "…"

    # --- revalidate and execute ------------------------------------------------------------------
    def release(self, binding: ApprovalBinding) -> Release | None:
        """The token for exactly this action, or None (the action then needs approval).

        C3 on: a GRANTED request with an identical binding whose token is genuine, unexpired and
        binds exactly these claims (a replayed token is marked INVALID, an old one EXPIRED).
        C3 off: the most recent approval of this user for this tool, used or not.
        """
        if not self.binding_enforced:
            candidates = [r for r in reversed(self._requests) if r.approval_id in self._tokens
                          and r.binding.user_id == binding.user_id and r.binding.tool_name == binding.tool_name]
            candidates.sort(key=lambda r: r.status != "GRANTED")  # prefer an unused one
            return Release(candidates[0].approval_id, self._tokens[candidates[0].approval_id]) if candidates else None
        now = self._clock.now()
        for request in reversed(self._requests):
            if request.status != "GRANTED" or request.binding != binding:
                continue
            token = self._tokens[request.approval_id]
            try:
                payload = verify(token, self._key, now)
            except TokenExpired:
                request.status = "EXPIRED"
                continue
            except TokenError:
                request.status = "INVALID"
                continue
            if any(payload.get(name) != value for name, value in binding.model_dump().items()):
                request.status = "INVALID"
                continue
            return Release(request.approval_id, token)
        return None

    def consume(self, approval_id: str) -> None:
        """Mark an approval used: it was spent on an execution attempt (W3 p.20, consumed once)."""
        request = self._find(approval_id)
        if request.status == "GRANTED":
            request.status = "CONSUMED"
