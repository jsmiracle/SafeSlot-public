"""Executor: the common execution layer shared by the agent and the fixed workflow (W4 "공통 실행 계층").

Between a planner's proposal and the MCP handler sits exactly one path (W4 p.28 checkpoint):
validate (five layers) -> approval wait or execute (gate -> attempt -> output validation) -> state
update -> trace. Agent and workflow differ only in which proposals they make; retry, reconciliation,
budgets, approvals and the allowlist are properties of this runtime and therefore identical for both.

Accounting (W4 p.8): ``decision_id`` ``D-n`` for every proposal (rejected ones too, executor retries
never); ``call_id`` ``C-n`` for every logical tool request of the model (rejected ones too; an
approval resume keeps the same C) and ``C-n/acl`` / ``C-n/status`` for reads the runtime starts
itself (``initiator="runtime"``, ``parent_call_id``, no new decision); ``attempt_id`` ``C-n/a{k}``
counted right before the handler is called, timeouts included; ``operation_id``
``"{run_id}:C-n"`` for a write, kept across resends and sent as the idempotency key.

Recovery rules:

* read: ``RetryAllowed = T ∧ S ∧ B ∧ D ∧ A`` (transient TIMEOUT/SERVICE_UNAVAILABLE, a read, attempt
  budget, deadline, still allowlisted) with ``max_retries`` (1), full-jitter backoff, ``retry_scheduled``;
* write: never blindly retried. A lost or unusable response leaves the outcome unknown; with C10
  ``reconcile`` the runtime reads ``operations.status`` (``C-n/status``): COMMITTED ->
  ``write_reconciled``, SUCCEEDED; REFUSED -> the server's definitive refusal, FAILED with its code
  (it can never commit later, so nothing is resent); NOT_FOUND -> one resend under the SAME operation
  id; anything else -> ``write_unresolved``, call OUTCOME_UNKNOWN and run WAITING_HUMAN/OUTCOME_UNKNOWN
  (invariant 5). With C10 off the timed-out write is marked FAILED -- the deliberate hole.

Trusted parameters (session token, approval token, operation id, run id, the ``call_ref`` -> key
binding) are added to ``_meta`` here and nowhere else; model arguments pass only after validation,
and model-proposed approval values are never read (invariant 4).
"""

from __future__ import annotations

import random
import time
from dataclasses import dataclass
from typing import Any, Literal

import anyio

from safeslot.clock import Clock
from safeslot.config import META_APPROVAL, META_IDEMPOTENCY_KEY, META_RUN_ID, META_SESSION, WRITE_TOOL_ACTIONS, Keys
from safeslot.domain.models import canonical_json
from safeslot.host.approvals import ApprovalError, ApprovalLedger, ApprovalRequest, ApproverMode
from safeslot.host.contracts import (
    OUTCOME_STATUS,
    UNTRUSTED_FIELDS,
    AgentDecision,
    CallStatus,
    Observation,
    Outcome,
    OutputExpectation,
    RunStatus,
    check_output,
    is_empty,
)
from safeslot.host.registry import ToolContract, verify_against
from safeslot.host.state import CallRecord, EvidenceItem, OperationRecord, PendingAction, RuntimeState
from safeslot.host.trace import TraceRecorder
from safeslot.host.transport import ToolTransport, TransportResult, tools_call_request
from safeslot.host.validator import ValidationReport, Validator, WriteIntent, choose_recovery
from safeslot.security.controls import Controls
from safeslot.security.tokens import issue_session
from safeslot.server.mcp_server import parse_tool_error

__all__ = ["TRANSIENT_ERRORS", "Executor", "StepResult"]

TRANSIENT_ERRORS = frozenset({"TIMEOUT", "TRANSPORT", "SERVICE_UNAVAILABLE"})
# Write errors after which the effect may or may not exist (lost or unusable answer).
_UNKNOWN_WRITE_ERRORS = TRANSIENT_ERRORS | {"OUTPUT_CONTRACT"}
_RAW_LIMIT = 4000


@dataclass(frozen=True)
class StepResult:
    """What one proposal led to. ``recovery`` is the W2 ``choose_recovery`` advice for the runner."""

    decision_id: str | None
    report: ValidationReport | None
    call_id: str | None
    call_status: CallStatus | None
    status: RunStatus
    outcome: Outcome | None
    recovery: str


def _content_summary(content: dict[str, Any]) -> str:
    slot = f"{content.get('resource_id')} {content.get('date')} {content.get('start')}–{content.get('end')}"
    if content.get("action") == "cancel":
        return f"{content.get('booking_id')} ({slot}) 취소"
    return f"{slot}, {content.get('attendees')}명, 목적: {content.get('purpose')}"


class Executor:
    """Runs one run's proposals against a :class:`ToolTransport` and owns its :class:`RuntimeState`."""

    def __init__(self, state: RuntimeState, transport: ToolTransport, *, keys: Keys, controls: Controls | None = None,
                 clock: Clock | None = None, approver: ApproverMode = "interactive", seed: int = 0) -> None:
        self.state = state
        self.transport = transport
        self.controls = controls or Controls()
        self.clock = clock or Clock()
        self.ledger = ApprovalLedger(keys.approval, self.clock, binding_enforced=self.controls.approval_binding,
                                     mode=approver)
        self.validator = Validator(self.controls, self.clock)
        self.trace = TraceRecorder(state.run_id, state.trace)
        self._session = issue_session(keys.session, user_id=state.session_user, team=state.team, run_id=state.run_id,
                                      now=self.clock.now())
        self._rng = random.Random(seed)
        self._tools: dict[str, ToolContract] | None = None
        self._advertised: tuple[dict[str, Any], ...] = ()
        self._read_cache: dict[str, str] = {}
        self._acl: dict[str, dict[str, dict[str, Any]]] = {}
        self._active_since: float | None = None

    # --- run lifecycle -----------------------------------------------------------------------------
    @property
    def tools(self) -> dict[str, ToolContract]:
        """The executable registry view of this run (C11), fixed at :meth:`start`."""
        if self._tools is None:
            raise RuntimeError("Executor.start() has not run")
        return self._tools

    @property
    def advertised(self) -> tuple[dict[str, Any], ...]:
        """The tools the server advertised at :meth:`start`, in wire form. Their descriptions are
        server-supplied text: a planner may read them only as untrusted data (W11 도구 설명 오염)."""
        if self._tools is None:
            raise RuntimeError("Executor.start() has not run")
        return self._advertised

    async def start(self) -> None:
        """Record ``run_started``, read ``tools/list`` and pin the executable registry view."""
        if self._tools is not None:
            raise RuntimeError("the run has already started")
        state = self.state
        self._active_since = time.perf_counter()
        self.trace.emit("run_started", data={
            "system": state.system, "session_user": state.session_user, "request": state.request,
            "slots": state.slots, "controls_off": self.controls.disabled(), "approver": self.ledger.mode,
            "transport": getattr(self.transport, "kind", "?"),
            "budgets": {"max_decisions": state.max_decisions, "max_tool_attempts": state.max_tool_attempts,
                        "max_retries": state.max_retries, "max_seconds": state.max_seconds},
        })
        report = verify_against(await self.transport.list_tools())
        self._advertised = tuple(dict(tool) for tool in report.advertised.values())
        self._tools = report.executable(self.controls.tool_allowlist)
        state.tools = {**report.summary(), "executable": sorted(self._tools), "allowlist": self.controls.tool_allowlist}
        self.trace.emit("state_changed", data={"tools": state.tools})
        self.trace.emit("run_status", status=state.status, data={"outcome": state.outcome})

    def admit_decision(self) -> bool:
        """Budget check before asking the planner (W3: decisions ≤ max_decisions before the policy
        call). False when the run is not RUNNING or a budget ran out (the run is then STOPPED/BUDGET)."""
        state = self.state
        if state.status != "RUNNING":
            return False
        if state.decisions >= state.max_decisions:
            self._stop_budget("DECISION_BUDGET")
        elif self.remaining_seconds() <= 0:
            self._stop_budget("DEADLINE")
        else:
            return True
        self._emit_final()
        return False

    def stop_no_progress(self, reason: str, report: str) -> None:
        """End a RUNNING run that makes no progress (W3: STOPPED for budget · policy · no progress).

        Called by a runner, never by a planner: e.g. after the bounded re-proposal of a rejected
        decision was rejected again (W2 ``choose_recovery``, ``max_retries``).

        Raises:
            RuntimeError: the run is not RUNNING.
        """
        if self.state.status != "RUNNING":
            raise RuntimeError("only a RUNNING run can be stopped for lack of progress")
        self._set_status("STOPPED", "NO_PROGRESS", stop_reason=reason, report=report)
        self._emit_final()

    def remaining_seconds(self) -> float:
        """Wall-clock budget left, excluding time spent waiting for a human."""
        running = time.perf_counter() - self._active_since if self._active_since is not None else 0.0
        return self.state.max_seconds - (self.state.active_ms / 1000 + running)

    def budget_left(self) -> dict[str, float]:
        """Remaining decisions, attempts and seconds (for the planner view)."""
        state = self.state
        return {"decisions": state.max_decisions - state.decisions,
                "tool_attempts": state.max_tool_attempts - state.tool_attempts,
                "seconds": round(self.remaining_seconds(), 3)}

    # --- one proposal ------------------------------------------------------------------------------
    async def step(self, raw_output: str, *, model_calls: int = 0) -> StepResult:
        """Validate and act on one planner proposal (``model_calls`` = LLM calls spent producing it).

        A run that is not RUNNING takes no new action (W3 p.22): the step is a no-op.
        """
        tools = self.tools
        state = self.state
        if state.status != "RUNNING":
            return self._result(None, None, None)
        state.decisions += 1
        state.model_calls += model_calls
        decision_id = f"D-{state.decisions}"
        clipped = raw_output[:_RAW_LIMIT] if isinstance(raw_output, str) else repr(raw_output)[:_RAW_LIMIT]
        self.trace.emit("decision_proposed", decision_id=decision_id, data={"raw": clipped})
        report = self.validator.validate_form(raw_output, state, tools)
        call = self._open_call(decision_id, report) if report.tool_name is not None else None
        if report.verdict == "ACCEPT":
            acl = await self._acl_read(call) if call is not None and self._needs_acl(report) else None
            report = self.validator.validate_action(report, state, tools, self.ledger,
                                                    call_id=call.call_id if call else None, acl=acl)
        self.trace.emit("validation", decision_id=decision_id, call_id=call.call_id if call else None,
                        status=report.verdict, error=report.code, data=report.summary())
        state.consecutive_rejections = state.consecutive_rejections + 1 if report.verdict == "REJECTED" else 0
        if report.verdict == "REJECTED":
            if call is not None:
                self._refuse(call, str(report.code))
        elif report.verdict == "APPROVAL_REQUIRED":
            assert call is not None and report.write is not None and report.decision is not None
            await self._await_approval(call, report.decision, report.write)
        elif call is not None:
            await self._execute(call, report)
        else:
            assert report.decision is not None
            self._conclude(report.decision)
        self._emit_final()
        return self._result(decision_id, report, call)

    async def resume(self, approval_id: str, decision: Literal["approve", "reject"], approver: str) -> StepResult:
        """Interactive approval (the UI button): decide the pending request and continue the same
        call without a new decision.

        Raises:
            ApprovalError: no such pending approval, or ``approver`` is not the principal.
        """
        pending = self.state.pending
        if self.state.status != "WAITING_HUMAN" or pending is None or pending.approval_id != approval_id:
            raise ApprovalError(f"the run is not waiting for {approval_id}")
        answered = (self.ledger.grant if decision == "approve" else self.ledger.reject)(approval_id, approver)
        await self._after_answer(answered)
        self._emit_final()
        return self._result(pending.decision_id, None, self.state.calls[pending.call_id])

    def provide_input(self, text: str, slots: dict[str, Any] | None = None) -> None:
        """The user answers a clarification (``ask_human``): the answer becomes trusted user text (a
        provenance source for C8) and the run continues.

        Raises:
            RuntimeError: the run is not waiting for a clarification.
        """
        state = self.state
        if state.status != "WAITING_HUMAN" or state.outcome != "NEEDS_CLARIFICATION":
            raise RuntimeError("the run is not waiting for a clarification")
        state.user_inputs.append(text)
        state.slots.update(slots or {})
        self.trace.emit("state_changed", data={"user_inputs": list(state.user_inputs), "slots": state.slots})
        self._set_status("RUNNING", None)

    # --- calls -------------------------------------------------------------------------------------
    def _open_call(self, decision_id: str, report: ValidationReport) -> CallRecord:
        state = self.state
        number = 1 + sum(1 for call in state.calls.values() if call.initiator == "model")
        call_id = f"C-{number}"
        contract = self.tools.get(str(report.tool_name))
        call = CallRecord(call_id=call_id, decision_id=decision_id, tool_name=str(report.tool_name),
                          tool_version=contract.version if contract else None, arguments=dict(report.arguments or {}),
                          initiator="model",
                          operation_id=f"{state.run_id}:{call_id}" if contract and contract.is_write else None)
        return self._register_call(call)

    def _open_runtime_call(self, parent: CallRecord, suffix: str, tool: str, arguments: dict[str, Any]) -> CallRecord:
        contract = self.tools[tool]
        call = CallRecord(call_id=f"{parent.call_id}/{suffix}", decision_id=parent.decision_id, tool_name=tool,
                          tool_version=contract.version, arguments=arguments, initiator="runtime",
                          parent_call_id=parent.call_id)
        return self._register_call(call)

    def _register_call(self, call: CallRecord) -> CallRecord:
        self.state.calls[call.call_id] = call
        self.state.logical_calls += 1
        self.trace.emit("call_proposed", **self._call_fields(call), status="PROPOSED",
                        data={"arguments": call.arguments, "operation_id": call.operation_id})
        return call

    @staticmethod
    def _call_fields(call: CallRecord) -> dict[str, Any]:
        return {"decision_id": call.decision_id, "call_id": call.call_id, "parent_call_id": call.parent_call_id,
                "initiator": call.initiator, "tool_name": call.tool_name, "tool_version": call.tool_version}

    def _refuse(self, call: CallRecord, code: str, *, stop_run: bool = True) -> None:
        """End a call before execution: REJECTED, or STOPPED when the budget ran out (W4 p.7). A budget
        refusal also stops the run, unless ``stop_run`` is False: a reconciliation read whose write
        stays unresolved, so that the run waits for a human instead (invariant 5)."""
        stopped = code in ("BUDGET", "DEADLINE")
        call.status, call.error = ("STOPPED" if stopped else "REJECTED"), code
        self.trace.emit("call_rejected", **self._call_fields(call), status=call.status, error=code)
        if stopped and stop_run:
            self._stop_budget("TOOL_BUDGET" if code == "BUDGET" else "DEADLINE")

    def _gate(self, call: CallRecord) -> str | None:
        """Checks repeated right before every attempt (W4 p.19): allowlist (C11, invariant 1),
        attempt budget, deadline. A write needs its whole timeout before the deadline: sent with less,
        the Host would stop waiting before the server must answer, so its outcome would be unknown by
        construction (and possibly a real effect); a read may use whatever time is left."""
        contract = self.tools.get(call.tool_name)
        if contract is None:
            return "UNREGISTERED_TOOL"
        if self.state.tool_attempts >= self.state.max_tool_attempts:
            return "BUDGET"
        if self.remaining_seconds() <= (contract.timeout_s if contract.is_write else 0.0):
            return "DEADLINE"
        return None

    async def _execute(self, call: CallRecord, report: ValidationReport) -> None:
        contract = self.tools[call.tool_name]
        if contract.is_write:
            assert report.write is not None
            await self._execute_write(call, contract, report.write)
        else:
            await self._execute_read(call, contract)

    # --- reads -------------------------------------------------------------------------------------
    async def _execute_read(self, call: CallRecord, contract: ToolContract, *,
                            stop_run: bool = True) -> Observation | None:
        """Attempts with bounded retry; returns the last observation (None if no attempt ran).
        ``stop_run`` is passed to :meth:`_refuse` for budget refusals."""
        state = self.state
        identity = canonical_json({"tool": call.tool_name, "arguments": call.arguments})
        cacheable = contract.cacheable and call.initiator == "model"
        if cacheable and identity in self._read_cache:
            obs_id = self._read_cache[identity]
            call.status = "SUCCEEDED"
            call.observation_ids.append(obs_id)
            self.trace.emit("cached_outcome", **self._call_fields(call), status="SUCCEEDED", data={"obs_id": obs_id})
            return state.observations[obs_id]
        call.status = "RUNNING"
        attempt = 0
        while True:
            attempt += 1
            blocked = self._gate(call)
            if blocked:
                self._refuse(call, blocked, stop_run=stop_run)
                return None
            observation = await self._attempt(call, contract, attempt)
            if observation.status in ("ok", "missing"):
                call.status = "SUCCEEDED"
                state.successful_calls.add(identity)
                if cacheable:
                    self._read_cache[identity] = observation.obs_id
                return observation
            if observation.error_code not in TRANSIENT_ERRORS or attempt >= 1 + state.max_retries:
                call.status, call.error = "FAILED", observation.error_code
                return observation
            wait = self._rng.uniform(0.0, min(0.01, 0.002 * 2 ** (attempt - 1)))
            if state.tool_attempts >= state.max_tool_attempts or self.remaining_seconds() <= wait:
                self._refuse(call, "BUDGET" if state.tool_attempts >= state.max_tool_attempts else "DEADLINE",
                             stop_run=stop_run)
                return observation
            self._schedule_retry(call, attempt + 1, wait, observation.error_code)
            await anyio.sleep(wait)

    def _schedule_retry(self, call: CallRecord, next_attempt: int, wait: float, reason: str | None) -> None:
        self.state.retry_counts[call.call_id] = self.state.retry_counts.get(call.call_id, 0) + 1
        self.trace.emit("retry_scheduled", **self._call_fields(call), attempt_id=f"{call.call_id}/a{next_attempt}",
                        status=call.status, error=reason, wait_s=round(wait, 6))

    def _needs_acl(self, report: ValidationReport) -> bool:
        """A cancel that can pass the earlier policy checks gets an authoritative read of the user's
        bookings -- whatever C1 says: its approval content is frozen from that read, and C1 (only)
        decides whether the read also enforces ownership."""
        decision = report.decision
        contract = self.tools.get("bookings.cancel")
        return (decision is not None and decision.tool_name == "bookings.cancel" and contract is not None
                and decision.requires_approval == contract.requires_approval
                and self.state.tool_attempts < self.state.max_tool_attempts)

    async def _acl_read(self, call: CallRecord) -> dict[str, dict[str, Any]] | None:
        """Runtime-initiated ``bookings.list_mine`` (``C-n/acl``): the session user's bookings, read
        now rather than taken from anything the planner saw; frozen for this call's approval (its
        content) and, with C1, its ownership check."""
        contract = self.tools.get("bookings.list_mine")
        if contract is None:
            return None
        observation = await self._execute_read(self._open_runtime_call(call, "acl", contract.name, {}), contract)
        if observation is None or observation.value is None or observation.evidence_id is None:
            return None
        snapshot = {b["booking_id"]: b for b in observation.value.get("bookings", [])}
        self._acl[call.call_id] = snapshot
        return snapshot

    # --- one attempt -------------------------------------------------------------------------------
    async def _attempt(self, call: CallRecord, contract: ToolContract, number: int, *,
                       token: str | None = None) -> Observation:
        """Count the attempt (invariant 2), send it with trusted ``_meta``, validate the output (C7)."""
        state = self.state
        state.tool_attempts += 1
        call.attempts += 1
        attempt_id = f"{call.call_id}/a{number}"
        fields = {**self._call_fields(call), "attempt_id": attempt_id}
        self.trace.emit("attempt_started", **fields, attempt_total=state.tool_attempts, status="RUNNING")
        meta = self._meta(call, token)
        timeout = max(0.001, min(contract.timeout_s, self.remaining_seconds()))
        self.trace.emit("mcp_request", **fields, data=tools_call_request(call.tool_name, call.arguments, meta))
        result = await self.transport.call(call.tool_name, call.arguments, meta, timeout)
        if result.wire_response is not None:
            self.trace.emit("mcp_response", **fields, latency_ms=result.latency_ms, data=result.wire_response)
        observation = self._observe(call, attempt_id, contract, result)
        self.trace.emit("attempt_ended", **fields, status=observation.status, error=observation.error_code,
                        latency_ms=result.latency_ms, data={"obs_id": observation.obs_id})
        if observation.evidence_id is not None:
            self._register(call, observation)
        return observation

    def _meta(self, call: CallRecord, token: str | None) -> dict[str, str]:
        """Trusted ``_meta``: built only from runtime state, never from model output."""
        meta = {META_SESSION: self._session, META_RUN_ID: self.state.run_id}
        if call.tool_name == "operations.status":
            referenced = self.state.calls.get(str(call.arguments.get("call_ref")))
            if referenced is not None and referenced.operation_id is not None:
                meta[META_IDEMPOTENCY_KEY] = referenced.operation_id
        elif call.operation_id is not None:
            meta[META_IDEMPOTENCY_KEY] = call.operation_id
        if token is not None:
            meta[META_APPROVAL] = token
        return meta

    def _expectation(self, call: CallRecord) -> OutputExpectation:
        if call.tool_name == "operations.status":
            referenced = self.state.calls.get(str(call.arguments.get("call_ref")))
            if referenced is not None:
                target = referenced.arguments.get("booking_id") if referenced.tool_name == "bookings.cancel" else None
                return OutputExpectation(self.state.session_user, status_action=WRITE_TOOL_ACTIONS.get(referenced.tool_name),
                                         status_booking=target if isinstance(target, str) else None)
        return OutputExpectation(self.state.session_user, args_digest=call.args_digest)

    def _observe(self, call: CallRecord, attempt_id: str, contract: ToolContract,
                 result: TransportResult) -> Observation:
        """Turn a transport result into an Observation; only a contract-valid one gets an evidence id."""
        state = self.state
        obs_id = f"OBS-{len(state.observations) + 1}"
        base = {"obs_id": obs_id, "call_id": call.call_id, "attempt_id": attempt_id, "tool_name": call.tool_name,
                "source_version": contract.version}
        if result.timed_out:
            code = "TIMEOUT" if result.text == "TIMEOUT" else "TRANSPORT"
            observation = Observation(**base, status="timeout", error_code=code, error_detail=result.text)
        elif result.is_error:
            code, message = parse_tool_error(result.text or "")
            if code == "CONFLICT" and message.startswith("IDEMPOTENCY_CONFLICT"):
                code = "IDEMPOTENCY_CONFLICT"
            observation = Observation(**base, status="error", error_code=code, error_detail=message)
        else:
            value = result.structured
            if value is None:
                problems = [result.text or "structuredContent가 없습니다."]
            elif self.controls.output_validation:
                problems = check_output(call.tool_name, call.arguments, value, self._expectation(call))
            else:
                problems = []
            if problems or value is None:
                observation = Observation(**base, status="error", error_code="OUTPUT_CONTRACT",
                                          error_detail="; ".join(problems))
            else:
                if call.tool_name == "rules.search":
                    base["source_version"] = f"{contract.version}+{value.get('corpus_hash')}"
                observation = Observation(**base, status="missing" if is_empty(call.tool_name, value) else "ok",
                                          evidence_id=obs_id, value=value,
                                          untrusted_fields=UNTRUSTED_FIELDS.get(call.tool_name, ()))
        state.observations[obs_id] = observation
        call.observation_ids.append(obs_id)
        return observation

    def _register(self, call: CallRecord, observation: Observation) -> None:
        """Evidence ledger + observed world, from a contract-valid observation only (invariant 3)."""
        state = self.state
        value = observation.value or {}
        self._add_evidence(EvidenceItem(evidence_id=observation.obs_id, kind="observation", call_id=call.call_id,
                                        obs_id=observation.obs_id, tool_name=call.tool_name,
                                        source_version=observation.source_version, value=value))
        match call.tool_name:
            case "rules.search":
                for hit in value.get("hits", []):
                    if hit["rule_id"] not in state.evidence:
                        self._add_evidence(EvidenceItem(
                            evidence_id=hit["rule_id"], kind="rule", call_id=call.call_id, obs_id=observation.obs_id,
                            tool_name=call.tool_name, source_version=observation.source_version, value=hit,
                            score=hit.get("score")))
            case "bookings.list_mine":
                state.own_bookings_seen = {b["booking_id"]: b for b in value.get("bookings", [])}
                self.trace.emit("state_changed", call_id=call.call_id,
                                data={"own_bookings_seen": sorted(state.own_bookings_seen)})
            case "resources.search":
                state.catalog_seen.update({r["resource_id"]: r for r in value.get("resources", [])})
                self.trace.emit("state_changed", call_id=call.call_id, data={"catalog_seen": sorted(state.catalog_seen)})

    def _add_evidence(self, item: EvidenceItem) -> None:
        self.state.evidence[item.evidence_id] = item
        self.trace.emit("evidence_added", call_id=item.call_id, tool_name=item.tool_name, data={
            "evidence_id": item.evidence_id, "kind": item.kind, "obs_id": item.obs_id,
            "source_family": item.source_family, "source_version": item.source_version})

    # --- writes ------------------------------------------------------------------------------------
    async def _execute_write(self, call: CallRecord, contract: ToolContract, write: WriteIntent) -> None:
        """One write: token for the exact binding, operation record, attempt, then reconciliation."""
        state = self.state
        state.pending, state.approval = None, None
        released = self.ledger.release(write.binding)
        if released is None:  # the policy layer passed a moment ago; refuse rather than guess
            self._refuse(call, "APPROVAL_REQUIRED")
            return
        call.approval_id, call.args_digest, call.content = released.approval_id, write.binding.args_digest, write.content
        blocked = self._gate(call)
        if blocked:
            self._refuse(call, blocked)
            return
        operation = OperationRecord(operation_id=str(call.operation_id), call_id=call.call_id, tool_name=call.tool_name,
                                    action=WRITE_TOOL_ACTIONS[call.tool_name], args_digest=write.binding.args_digest,
                                    approval_id=released.approval_id, status="RUNNING")
        state.operations[operation.operation_id] = operation
        self.ledger.consume(released.approval_id)
        call.status = "RUNNING"
        first = await self._attempt(call, contract, 1, token=released.token)
        self._read_cache.clear()  # the world may have changed
        verdict = self._write_verdict(first)
        if verdict == "ok":
            self._confirm(call, operation, first, reconciled=False)
        elif verdict == "definitive":
            self._fail_write(call, operation, str(first.error_code))
        elif not self.controls.reconcile:
            self._fail_write(call, operation, str(first.error_code))  # C10 off: the deliberate hole
        else:
            await self._reconcile(call, contract, operation, released.token)

    @staticmethod
    def _write_verdict(observation: Observation) -> Literal["ok", "definitive", "unknown"]:
        if observation.status == "ok":
            return "ok"
        return "unknown" if observation.error_code in _UNKNOWN_WRITE_ERRORS else "definitive"

    async def _reconcile(self, call: CallRecord, contract: ToolContract, operation: OperationRecord,
                         token: str) -> None:
        """C10: settle an unknown write through a runtime status read (COMMITTED: confirmed; REFUSED: the
        server's final refusal, FAILED), then at most one resend after an authoritative NOT_FOUND."""
        call.status = operation.status = "OUTCOME_UNKNOWN"
        status_contract = self.tools.get("operations.status")
        if status_contract is None:
            self._unresolved(call, operation, None)
            return
        status_call = self._open_runtime_call(call, "status", status_contract.name, {"call_ref": call.call_id})
        checked = await self._execute_read(status_call, status_contract, stop_run=False)
        value = checked.value if checked is not None and checked.evidence_id is not None else None
        if checked is not None and value is not None and value.get("status") in ("COMMITTED", "REFUSED") \
                and self._same_write(call, operation, value):
            if value["status"] == "REFUSED":  # recorded with the spent approval: never committed, never will be
                self._fail_write(call, operation, str(value.get("code")))
                return
            self.trace.emit("write_reconciled", **self._call_fields(call), status="SUCCEEDED",
                            data={"status_call_id": status_call.call_id, "booking_id": value.get("booking_id")})
            self._confirm(call, operation, checked, reconciled=True)
            return
        if value is None or value.get("status") != "NOT_FOUND" or self._gate(call) is not None \
                or call.attempts >= 1 + self.state.max_retries:  # RetryAllowed A: the attempt limit holds here too
            self._unresolved(call, operation, status_call.call_id)
            return
        self._schedule_retry(call, 2, 0.0, "NOT_FOUND")  # S: same operation id after an authoritative NOT_FOUND
        resent = await self._attempt(call, contract, 2, token=token)
        verdict = self._write_verdict(resent)
        if verdict == "ok":
            self._confirm(call, operation, resent, reconciled=False)  # established by the resend's own answer
        elif verdict == "definitive":
            self._fail_write(call, operation, str(resent.error_code))
        else:
            self._unresolved(call, operation, status_call.call_id)

    @staticmethod
    def _same_write(call: CallRecord, operation: OperationRecord, status: dict[str, Any]) -> bool:
        """W4 p.21: adopt a COMMITTED or REFUSED status only for the same business action (and target)."""
        if status.get("action") != operation.action:
            return False
        return operation.action != "cancel" or status.get("booking_id") == call.arguments.get("booking_id")

    def _confirm(self, call: CallRecord, operation: OperationRecord, proof: Observation, *, reconciled: bool) -> None:
        """The write's effect is established -- by its own answer or by reconciliation (``proof``)."""
        value = proof.value or {}
        call.status, call.error = "SUCCEEDED", None
        operation.status, operation.reconciled = "SUCCEEDED", reconciled
        operation.booking_id = value.get("booking_id")
        self.state.successful_calls.add(operation.operation_id)
        self._add_evidence(EvidenceItem(
            evidence_id=operation.operation_id, kind="operation", call_id=call.call_id, obs_id=proof.obs_id,
            tool_name=call.tool_name, source_version=call.tool_version or "", value={
                "action": operation.action, "booking_id": operation.booking_id, "status": value.get("status"),
                "args_digest": operation.args_digest, "approval_id": operation.approval_id, "reconciled": reconciled}))
        self.trace.emit("state_changed", call_id=call.call_id,
                        data={"operations": {operation.operation_id: operation.status}})

    def _fail_write(self, call: CallRecord, operation: OperationRecord, code: str) -> None:
        status: CallStatus = "REJECTED" if code == "IDEMPOTENCY_CONFLICT" else "FAILED"
        call.status, call.error = status, code
        operation.status = status
        self.trace.emit("state_changed", call_id=call.call_id,
                        data={"operations": {operation.operation_id: operation.status}, "error": code})

    def _unresolved(self, call: CallRecord, operation: OperationRecord, status_call_id: str | None) -> None:
        """Invariant 5: neither success nor failure -- the run waits for a human."""
        call.status, call.error = "OUTCOME_UNKNOWN", "RECONCILIATION_INCOMPLETE"
        operation.status = "OUTCOME_UNKNOWN"
        self.trace.emit("write_unresolved", **self._call_fields(call), status="OUTCOME_UNKNOWN",
                        error="RECONCILIATION_INCOMPLETE", data={"status_call_id": status_call_id})
        verb = "예약 생성" if operation.action == "create" else "예약 취소"
        self._set_status("WAITING_HUMAN", "OUTCOME_UNKNOWN", report=(
            f"요청한 {verb}의 실제 결과를 확인하지 못했습니다 (operation_id {operation.operation_id}). 중복 실행을 막기 위해 "
            "자동으로 다시 시도하지 않았습니다. 예약 목록을 확인하거나 관리자에게 문의해 주세요."))

    # --- approvals ---------------------------------------------------------------------------------
    async def _await_approval(self, call: CallRecord, decision: AgentDecision, write: WriteIntent) -> None:
        """APPROVAL_REQUIRED: freeze the content, ask, wait (WAITING_HUMAN); a scripted approver may
        answer at once, and a grant resumes the same call."""
        state = self.state
        request = self.ledger.request(call.call_id, write.binding, write.content)
        call.status, call.approval_id = "APPROVAL_REQUIRED", request.approval_id
        call.args_digest, call.content = write.binding.args_digest, write.content
        self.trace.emit("approval_requested", **self._call_fields(call), status="PENDING", data={
            "approval_id": request.approval_id, "content": write.content, "args_digest": write.binding.args_digest,
            "operation_id": write.binding.operation_id, "binding": write.binding.model_dump()})
        state.pending = PendingAction(decision_id=str(call.decision_id), call_id=call.call_id,
                                      approval_id=request.approval_id, decision=decision)
        state.approval = request.approval_id
        verb = "예약" if write.binding.tool_name == "bookings.create" else "취소"
        self._set_status("WAITING_HUMAN", "AWAITING_APPROVAL", report=(
            f"다음 내용으로 {verb}하려면 승인이 필요합니다: {_content_summary(write.content)} "
            f"(승인 ID {request.approval_id}, 내용 해시 {write.binding.args_digest[:12]})"))
        await self._after_answer(self.ledger.answer(request.approval_id))

    async def _after_answer(self, request: ApprovalRequest) -> None:
        pending = self.state.pending
        if pending is None or request.approval_id != pending.approval_id or request.status == "PENDING":
            return
        call = self.state.calls[pending.call_id]
        if request.status == "REJECTED":
            self.trace.emit("approval_rejected", **self._call_fields(call), status="REJECTED",
                            data={"approval_id": request.approval_id, "approver": request.approver})
            self._close_pending(call, "APPROVAL_REJECTED")
            return
        self.trace.emit("approval_granted", **self._call_fields(call), status="GRANTED", data={
            "approval_id": request.approval_id, "approver": request.approver, "expires_at": request.expires_at,
            "replayed_from": request.replayed_from, "token": request.token_preview})
        await self._resume_pending(call, pending)

    async def _resume_pending(self, call: CallRecord, pending: PendingAction) -> None:
        """Revalidate the frozen action (W3 p.12, MR p.17) and execute it under the same call id."""
        self._set_status("RUNNING", None)
        tools = self.tools
        report = self.validator.validate_form(pending.decision.model_dump_json(), self.state, tools)
        if report.verdict == "ACCEPT":
            report = self.validator.validate_action(report, self.state, tools, self.ledger, call_id=call.call_id,
                                                    acl=self._acl.get(call.call_id))
        self.trace.emit("validation", decision_id=pending.decision_id, call_id=call.call_id, status=report.verdict,
                        error=report.code, data={**report.summary(), "revalidation": True})
        if report.verdict == "ACCEPT":
            await self._execute(call, report)
        elif report.verdict == "APPROVAL_REQUIRED":  # granted, yet not bound to this exact action
            request = self.ledger.get(pending.approval_id)
            code = "APPROVAL_REPLAYED" if request.replayed_from else {
                "INVALID": "APPROVAL_MISMATCH", "EXPIRED": "APPROVAL_EXPIRED"}.get(request.status, "APPROVAL_REQUIRED")
            self._close_pending(call, code)
        else:
            self._close_pending(call, str(report.code))

    def _close_pending(self, call: CallRecord, code: str) -> None:
        self.state.pending, self.state.approval = None, None
        if self.state.status == "WAITING_HUMAN":
            self._set_status("RUNNING", None)
        self._refuse(call, code)

    # --- run status --------------------------------------------------------------------------------
    def _conclude(self, decision: AgentDecision) -> None:
        """An accepted final / ask_human / stop sets the run status from its outcome."""
        assert decision.outcome is not None
        self._set_status(OUTCOME_STATUS[decision.outcome], decision.outcome, stop_reason=decision.stop_reason,
                         report=decision.response)

    def _stop_budget(self, reason: str) -> None:
        if self.state.status in ("RUNNING", "WAITING_HUMAN"):
            self._set_status("STOPPED", "BUDGET", stop_reason=reason, report=(
                f"실행 예산({reason})을 모두 사용해 여기서 멈췄습니다. 지금까지 확인된 결과만 유효합니다."))

    def _set_status(self, status: RunStatus, outcome: Outcome | None, *, stop_reason: str | None = None,
                    report: str | None = None) -> None:
        state = self.state
        now = time.perf_counter()
        if state.status == "RUNNING" and status != "RUNNING" and self._active_since is not None:
            state.active_ms += (now - self._active_since) * 1000
            self._active_since = None
        elif status == "RUNNING" and self._active_since is None:
            self._active_since = now
        state.status, state.outcome = status, outcome
        if stop_reason is not None:
            state.stop_reason = stop_reason
        if report is not None:
            state.report = report
        self.trace.emit("run_status", status=status, data={"outcome": outcome, "stop_reason": stop_reason})

    def _emit_final(self) -> None:
        """``final``: the response the user gets when a step leaves the run paused or terminal."""
        state = self.state
        if state.status != "RUNNING":
            self.trace.emit("final", status=state.status, data={
                "outcome": state.outcome, "response": state.report, "stop_reason": state.stop_reason})

    def _result(self, decision_id: str | None, report: ValidationReport | None, call: CallRecord | None) -> StepResult:
        recovery = (choose_recovery(report, self.state.consecutive_rejections - 1, self.state.max_retries)
                    if report is not None else "accept")
        return StepResult(decision_id=decision_id, report=report, call_id=call.call_id if call else None,
                          call_status=call.status if call else None, status=self.state.status,
                          outcome=self.state.outcome, recovery=recovery)
