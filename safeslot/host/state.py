"""RuntimeState: the authoritative structure of one run (lecture W3 p.16, SPEC section 4.5).

Field names follow the W3 ``State`` class where the lecture names them (``status, decisions,
tool_attempts, max_decisions, max_tool_attempts, max_retries, evidence, observations, retry_counts,
successful_calls, pending, approval, trace, stop_reason, report``); the SafeSlot fields add the run's
identity, the parsed request, the outcome code, the Logical Call / Operation ledgers and the parts
of the world the run has observed. Only the executor changes a state; planners read it.

``slots`` is the trusted, deterministic parse of the user's request: ``planners/parse.py``
``Slots.to_dict()``. The runtime's provenance check (C8) reads ``intent``/``intents``,
``resource_id``/``resource_candidates``, ``date``, ``start``, ``end`` and ``booking_id``/``booking_ids``;
``user_inputs`` are later answers of the user (explicit choices), trusted like the request.
"""

from __future__ import annotations

import secrets
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, SkipValidation, computed_field

from safeslot.config import SERVER_ID
from safeslot.host.contracts import REQUEST_ID_PATTERN, AgentDecision, CallStatus, Observation, Outcome, RunStatus
from safeslot.host.trace import TraceEvent

__all__ = ["CallRecord", "EvidenceItem", "OperationRecord", "PendingAction", "RuntimeState", "new_run_id"]


def new_run_id() -> str:
    """A fresh run id that is also a valid decision ``request_id`` (``RUN-`` + 8 hex digits)."""
    return "RUN-" + secrets.token_hex(4).upper()


class CallRecord(BaseModel):
    """One Logical Call (W4 p.8): proposed by the model or started by the runtime."""

    model_config = ConfigDict(extra="forbid")

    call_id: str
    decision_id: str | None
    tool_name: str
    tool_version: str | None
    arguments: dict[str, Any]
    initiator: Literal["model", "runtime"]
    parent_call_id: str | None = None
    operation_id: str | None = None
    status: CallStatus = "PROPOSED"
    error: str | None = None
    attempts: int = 0
    observation_ids: list[str] = Field(default_factory=list)
    approval_id: str | None = None
    args_digest: str | None = None
    content: dict[str, Any] | None = None  # frozen write content shown on the approval card


class OperationRecord(BaseModel):
    """One business intent of a write (W4 p.8 ``operation_id`` = the idempotency key)."""

    model_config = ConfigDict(extra="forbid")

    operation_id: str
    call_id: str
    tool_name: str
    action: Literal["create", "cancel"]
    args_digest: str
    approval_id: str | None
    status: CallStatus
    booking_id: str | None = None
    reconciled: bool = False


class EvidenceItem(BaseModel):
    """An entry of the evidence ledger: a contract-valid observation, a retrieved rule, or a
    committed operation (W4 "Evidence Ledger", W5 provenance metadata)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    evidence_id: str
    kind: Literal["observation", "rule", "operation"]
    call_id: str
    obs_id: str | None
    tool_name: str
    source_family: str = SERVER_ID
    source_version: str
    value: Any
    score: float | None = None


class PendingAction(BaseModel):
    """The exact action waiting for approval (W3 ``pending``): resumed under the same call id."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    decision_id: str
    call_id: str
    approval_id: str
    decision: SkipValidation[AgentDecision]  # validated against the run's registry view when proposed


class RuntimeState(BaseModel):
    """Runtime-owned run state. Budgets and approvals are never written from model output (W3 p.3)."""

    model_config = ConfigDict(extra="forbid")

    # identity of the run
    run_id: Annotated[str, Field(pattern=REQUEST_ID_PATTERN)]
    system: Literal["agent", "workflow"]
    session_user: str
    team: str | None
    request: str
    slots: dict[str, Any] = Field(default_factory=dict)
    user_inputs: list[str] = Field(default_factory=list)
    # W3 status and budgets
    status: RunStatus = "RUNNING"
    outcome: Outcome | None = None
    decisions: int = 0
    tool_attempts: int = 0
    max_decisions: int = 8
    max_tool_attempts: int = 6
    max_retries: int = 1
    max_seconds: float = 20.0
    # W3 data
    evidence: dict[str, EvidenceItem] = Field(default_factory=dict)
    observations: dict[str, Observation] = Field(default_factory=dict)
    retry_counts: dict[str, int] = Field(default_factory=dict)
    successful_calls: set[str] = Field(default_factory=set)
    # W3 control
    pending: PendingAction | None = None
    approval: str | None = None
    trace: list[TraceEvent] = Field(default_factory=list)
    stop_reason: str | None = None
    report: str | None = None
    # SafeSlot accounting and observed world
    logical_calls: int = 0
    model_calls: int = 0
    consecutive_rejections: int = 0
    active_ms: float = 0.0
    calls: dict[str, CallRecord] = Field(default_factory=dict)
    operations: dict[str, OperationRecord] = Field(default_factory=dict)
    catalog_seen: dict[str, dict[str, Any]] = Field(default_factory=dict)
    own_bookings_seen: dict[str, dict[str, Any]] = Field(default_factory=dict)
    tools: dict[str, Any] = Field(default_factory=dict)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def usage(self) -> dict[str, Any]:
        """W12 run-record ``usage``: cost unit = tool attempts + model calls."""
        return {
            "decisions": self.decisions,
            "logical_calls": self.logical_calls,
            "tool_attempts": self.tool_attempts,
            "retries": sum(self.retry_counts.values()),
            "model_calls": self.model_calls,
            "cost": self.tool_attempts + self.model_calls,
            "active_ms": round(self.active_ms, 3),
        }

    def find_draft(self, draft_id: str) -> Observation | None:
        """The contract-valid ``bookings.draft`` observation that produced ``draft_id``, if any."""
        for observation in self.observations.values():
            if (observation.tool_name == "bookings.draft" and observation.evidence_id is not None
                    and observation.value is not None and observation.value.get("draft_id") == draft_id):
                return observation
        return None

    def unresolved_writes(self) -> list[OperationRecord]:
        """Writes whose effect is still unknown (invariant 5)."""
        return [op for op in self.operations.values() if op.status == "OUTCOME_UNKNOWN"]

    def succeeded_operations(self, action: Literal["create", "cancel"]) -> list[OperationRecord]:
        """Writes of this run that are confirmed (directly or by reconciliation)."""
        return [op for op in self.operations.values() if op.action == action and op.status == "SUCCEEDED"]
