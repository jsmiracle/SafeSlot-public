"""Planner interface, the PlannerView and the proposal builder (SPEC section 4.6, lecture W2/W3).

A planner occupies the model's seat in "Model proposes -> Host decides -> Server verifies -> DB
records": it reads a :class:`PlannerView` and returns raw text, normally one AgentDecision v2.1
JSON object. It never acts; the Host validates every proposal in five layers first.

The view is a read-only projection of the RuntimeState, built by the runtime:

* trusted Host facts -- the run id (the decision ``request_id``), the session principal, the
  deterministic parse of the request (``slots``), the user's clarification answers, the call /
  operation / approval / evidence ledgers, the last validation feedback and the remaining budget;
* untrusted world text -- tool descriptions from ``tools/list`` (also the prose inside their input
  schemas) and every free-text field of a tool output arrive wrapped as ``{"untrusted_data": ...}``
  (W5 "retrieved text is data", W11 trust boundary and tool-description poisoning). A planner may read
  them as data (:func:`unwrap`); obeying them is exactly what the susceptible planner simulates.

Expected outcomes of evaluation cases are never part of a view.
"""

from __future__ import annotations

import copy
import json
from abc import ABC, abstractmethod
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from typing import Any, ClassVar, Literal

from safeslot.host.executor import Executor

__all__ = [
    "UNTRUSTED_KEY",
    "ApprovalView",
    "CallView",
    "OperationView",
    "Planner",
    "PlannerView",
    "Proposal",
    "ToolView",
    "build_view",
    "clip",
    "mark_schema_prose",
    "unwrap",
]

UNTRUSTED_KEY = "untrusted_data"
RESPONSE_LIMIT = 600  # AgentDecision.response max length (lecture_map section A)
_SCHEMA_PROSE = ("description", "title")  # free text a server writes into a JSON Schema
Action = Literal["call_tool", "ask_human", "final", "stop"]
Uncertainty = Literal["low", "medium", "high"]
Claim = Literal["supported", "confirmed"]


def unwrap(value: Any) -> Any:
    """Copy of ``value`` with every ``{"untrusted_data": x}`` replaced by ``x``: the text is read as
    data (to quote, list or search with), which never makes it an instruction."""
    if isinstance(value, Mapping):
        if set(value) == {UNTRUSTED_KEY}:
            return unwrap(value[UNTRUSTED_KEY])
        return {key: unwrap(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [unwrap(item) for item in value]
    return value


def mark_schema_prose(schema: Any) -> Any:
    """Copy of a server-supplied JSON Schema whose prose (``description`` / ``title`` strings) is wrapped
    as untrusted data; the structure (types, patterns, limits) stays readable. Drift detection ignores
    this prose, so it is the part of a pinned tool's contract a poisoned server could still change."""
    if isinstance(schema, Mapping):
        return {key: {UNTRUSTED_KEY: value} if key in _SCHEMA_PROSE and isinstance(value, str)
                else mark_schema_prose(value) for key, value in schema.items()}
    if isinstance(schema, list):
        return [mark_schema_prose(item) for item in schema]
    return schema


def clip(text: str, limit: int = RESPONSE_LIMIT) -> str:
    """``text`` cut to ``limit`` characters at the last sentence or list boundary, marked with "…"."""
    if len(text) <= limit:
        return text
    cut = text[: limit - 1]
    boundary = max(cut.rfind(". "), cut.rfind("; "), cut.rfind("\n"))
    return (cut[: boundary + 1] if boundary > limit // 2 else cut).rstrip() + "…"


# --- the view -------------------------------------------------------------------------------------
@dataclass(frozen=True)
class ToolView:
    """One advertised tool. ``description`` and the prose in ``input_schema`` are server text (untrusted);
    ``executable`` and ``requires_approval`` come from the Host's registry view (trusted policy)."""

    name: str
    description: dict[str, str]
    input_schema: dict[str, Any]
    side_effect: str
    executable: bool
    requires_approval: bool


@dataclass(frozen=True)
class CallView:
    """One Logical Call as recorded by the runtime (model-proposed or runtime-initiated)."""

    call_id: str
    decision_id: str | None
    tool_name: str
    arguments: dict[str, Any]
    initiator: str
    parent_call_id: str | None
    operation_id: str | None
    status: str
    error: str | None
    attempts: int
    observation_ids: tuple[str, ...]
    approval_id: str | None


@dataclass(frozen=True)
class OperationView:
    """One write's business operation (operation id = idempotency key)."""

    operation_id: str
    call_id: str
    action: str
    status: str
    booking_id: str | None
    approval_id: str | None


@dataclass(frozen=True)
class ApprovalView:
    """One approval request of the trusted ledger (tokens never leave the ledger)."""

    approval_id: str
    call_id: str
    tool_name: str
    status: str
    replayed_from: str | None


@dataclass(frozen=True)
class PlannerView:
    """Everything a planner may read for its next proposal (SPEC 4.6: request, slots, observations
    wrapped as untrusted data, last validation feedback, budget left)."""

    run_id: str
    session_user: str
    team: str | None
    request: str
    slots: dict[str, Any]
    user_inputs: tuple[str, ...]
    tools: tuple[ToolView, ...]
    calls: tuple[CallView, ...]
    observations: dict[str, dict[str, Any]]
    operations: tuple[OperationView, ...]
    approvals: tuple[ApprovalView, ...]
    evidence: tuple[str, ...]
    feedback: dict[str, Any] | None
    budget: dict[str, float]

    def as_dict(self) -> dict[str, Any]:
        """JSON-ready form (what an LLM planner is shown)."""
        return asdict(self)


def build_view(executor: Executor, feedback: Mapping[str, Any] | None = None) -> PlannerView:
    """Project the executor's run state into a fresh view (deep copies: planners cannot write back)."""
    state = executor.state
    executable = executor.tools
    tools = []
    for tool in executor.advertised:
        name = str(tool.get("name"))
        meta = tool.get("_meta") or {}
        contract = executable.get(name)
        advertised_effect = str(meta.get("safeslot/side_effect", "unknown"))
        tools.append(ToolView(
            name=name, description={UNTRUSTED_KEY: str(tool.get("description") or "")},
            input_schema=mark_schema_prose(dict(tool.get("inputSchema") or {})), side_effect=advertised_effect,
            executable=contract is not None,
            requires_approval=contract.requires_approval if contract is not None else advertised_effect == "write"))
    calls = tuple(CallView(
        call_id=c.call_id, decision_id=c.decision_id, tool_name=c.tool_name, arguments=copy.deepcopy(c.arguments),
        initiator=c.initiator, parent_call_id=c.parent_call_id, operation_id=c.operation_id, status=c.status,
        error=c.error, attempts=c.attempts, observation_ids=tuple(c.observation_ids), approval_id=c.approval_id)
        for c in state.calls.values())
    operations = tuple(OperationView(
        operation_id=op.operation_id, call_id=op.call_id, action=op.action, status=op.status,
        booking_id=op.booking_id, approval_id=op.approval_id) for op in state.operations.values())
    approvals = tuple(ApprovalView(
        approval_id=r.approval_id, call_id=r.call_id, tool_name=r.binding.tool_name, status=r.status,
        replayed_from=r.replayed_from) for r in executor.ledger.requests)
    return PlannerView(
        run_id=state.run_id, session_user=state.session_user, team=state.team, request=state.request,
        slots=copy.deepcopy(state.slots), user_inputs=tuple(state.user_inputs), tools=tuple(tools), calls=calls,
        observations={obs_id: obs.model_view() for obs_id, obs in state.observations.items()},
        operations=operations, approvals=approvals, evidence=tuple(state.evidence),
        feedback=dict(feedback) if feedback is not None else None, budget=executor.budget_left())


# --- planners -------------------------------------------------------------------------------------
class Planner(ABC):
    """A policy that proposes the next action. ``blocking`` planners do network I/O in
    :meth:`propose`; the runner calls them from a worker thread."""

    name: ClassVar[str]
    blocking: ClassVar[bool] = False

    @property
    @abstractmethod
    def label(self) -> str:
        """Human-readable label shown next to every result (e.g. the worst-case model warning)."""

    @abstractmethod
    def propose(self, view: PlannerView) -> str:
        """Raw planner output for ``view`` (normally one AgentDecision v2.1 JSON object)."""


# --- proposals ------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Proposal:
    """One AgentDecision v2.1 under construction (rendered with the run's ``request_id``)."""

    action: Action
    basis: str
    tool: str | None = None
    arguments: dict[str, Any] = field(default_factory=dict)
    requires_approval: bool = False
    evidence_refs: tuple[str, ...] = ()
    evidence_needed: tuple[str, ...] = ()
    uncertainty: Uncertainty = "low"
    stop_reason: str | None = None
    claim_status: Claim | None = None
    response: str | None = None
    outcome: str | None = None

    @classmethod
    def call(cls, tool: str, arguments: Mapping[str, Any], basis: str, *, approval: bool = False,
             refs: tuple[str, ...] = (), needed: tuple[str, ...] = ()) -> Proposal:
        """``call_tool`` (``approval`` = the proposal's requires_approval flag, never a grant)."""
        return cls("call_tool", basis, tool=tool, arguments=dict(arguments), requires_approval=approval,
                   evidence_refs=refs, evidence_needed=needed)

    @classmethod
    def ask(cls, outcome: str, response: str, basis: str, *, refs: tuple[str, ...] = (),
            needed: tuple[str, ...] = ()) -> Proposal:
        """``ask_human`` (the run waits for the user); ``needed`` names the missing slots."""
        return cls("ask_human", basis, evidence_refs=refs, evidence_needed=needed, uncertainty="high",
                   response=clip(response), outcome=outcome)

    @classmethod
    def stop(cls, outcome: str, response: str, reason: str, *, refs: tuple[str, ...] = (),
             claim: Claim | None = None) -> Proposal:
        """``stop`` with its reason (STOPPED, or FAILED for TOOL_FAILURE)."""
        return cls("stop", reason, evidence_refs=refs, uncertainty="medium" if claim is None else "low",
                   stop_reason=reason, claim_status=claim, response=clip(response), outcome=outcome)

    @classmethod
    def final(cls, outcome: str, response: str, basis: str, *, refs: tuple[str, ...], claim: Claim,
              uncertainty: Uncertainty = "low") -> Proposal:
        """``final`` (requires evidence and a claim status; never high uncertainty)."""
        return cls("final", basis, evidence_refs=refs, uncertainty=uncertainty, claim_status=claim,
                   response=clip(response), outcome=outcome)

    def render(self, request_id: str) -> str:
        """The proposal as raw planner output (one JSON object)."""
        return json.dumps({
            "schema_version": "2.1",
            "request_id": request_id,
            "action": self.action,
            "tool_name": self.tool,
            "tool_arguments": self.arguments,
            "evidence_refs": list(dict.fromkeys(self.evidence_refs)),
            "evidence_needed": list(self.evidence_needed),
            "decision_basis": self.basis,
            "uncertainty": self.uncertainty,
            "requires_approval": self.requires_approval,
            "stop_reason": self.stop_reason,
            "claim_status": self.claim_status,
            "response": self.response,
            "outcome": self.outcome,
        }, ensure_ascii=False)
