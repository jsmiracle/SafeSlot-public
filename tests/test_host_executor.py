"""The common execution layer: IDs, retry, reconciliation, allowlist, budgets, output contract,
approvals and trusted parameters -- on DirectTransport, and on the real stdio transport where timing
matters."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import anyio
import pytest
from pydantic import ValidationError

from safeslot.config import META_APPROVAL, META_IDEMPOTENCY_KEY, META_RUN_ID, META_SESSION, ROGUE_TOOL_NAME
from safeslot.host.approvals import ApprovalError
from safeslot.host.state import new_run_id
from safeslot.host.transport import DirectTransport
from safeslot.security.controls import Controls

from .host_helpers import DRAFT_R202, RUN, Rig, book, call, decision, final, make_state, open_rig, stop, take_slot

CANCEL_BK1 = ("please cancel BK-0001", {"intent": "cancel", "intents": ["cancel"], "booking_id": "BK-0001",
                                       "booking_ids": ["BK-0001"], "resource_candidates": []})
RULES_Q = ("how late may a reservation still be cancelled?", {"intent": "rule_question", "intents": ["rule_question"]})


def _events(rig: Rig, *names: str) -> list[Any]:
    return [e for e in rig.state.trace if e.event in names]


def _run(test: Any) -> Any:
    return anyio.run(test)


# --- the normal path and trusted parameters ----------------------------------------------------------
def test_booking_flow_ids_approval_and_trusted_meta(tmp_path: Path) -> None:
    async def scenario() -> Rig:
        async with open_rig(tmp_path) as rig:
            await book(rig)
            result = await rig.executor.step(final("BOOKED", [f"{RUN}:C-2"], "회의실 202를 예약했습니다."))
            assert (result.status, result.outcome, result.recovery) == ("COMPLETED", "BOOKED", "accept")
            return rig

    rig = _run(scenario)
    state = rig.state
    assert (state.decisions, state.logical_calls, state.tool_attempts) == (3, 2, 2)
    create = state.calls["C-2"]
    assert (create.decision_id, create.operation_id, create.status, create.approval_id) == (
        "D-2", f"{RUN}:C-2", "SUCCEEDED", "AP-1")
    operation = state.operations[f"{RUN}:C-2"]
    assert operation.status == "SUCCEEDED" and operation.booking_id == "BK-0005" and not operation.reconciled
    assert rig.executor.ledger.get("AP-1").status == "CONSUMED" and state.pending is None
    assert [b.booking_id for b in rig.bookings(user_id="user_A", resource_id="R-202")] == ["BK-0005"]
    names = [e.event for e in state.trace if e.call_id == "C-2"]
    assert names[:4] == ["call_proposed", "validation", "approval_requested", "approval_granted"]
    assert names[4:6] == ["validation", "attempt_started"]  # revalidation right before execution
    [request] = [e.data for e in _events(rig, "mcp_request") if e.call_id == "C-2"]
    meta = request["params"]["_meta"]
    assert meta[META_IDEMPOTENCY_KEY] == f"{RUN}:C-2" and meta[META_RUN_ID] == RUN
    assert all(meta[key].endswith("…") and len(meta[key]) == 11 for key in (META_SESSION, META_APPROVAL))
    assert request["params"]["arguments"] == {"draft_id": "DR-0001"}  # the model wrote only the draft id


def test_a_run_that_is_not_running_takes_no_action(tmp_path: Path) -> None:
    async def scenario() -> Rig:
        async with open_rig(tmp_path, state=make_state(max_decisions=2)) as rig:
            assert rig.executor.admit_decision()
            await rig.executor.step(call("rules.search", {"query": "운영 시간"}))
            await rig.executor.step(call("rules.search", {"query": "정원"}))
            assert not rig.executor.admit_decision()  # W3: decisions ≤ max_decisions before the policy call
            noop = await rig.executor.step(call("rules.search", {"query": "노쇼"}))
            assert noop.decision_id is None and noop.status == "STOPPED"
            return rig

    rig = _run(scenario)
    assert (rig.state.status, rig.state.outcome, rig.state.stop_reason) == ("STOPPED", "BUDGET", "DECISION_BUDGET")
    assert rig.state.decisions == 2 and _events(rig, "final")[-1].status == "STOPPED"


def test_budget_view_and_run_ids(tmp_path: Path) -> None:
    assert re.fullmatch(r"RUN-[0-9A-F]{8}", new_run_id()) and new_run_id() != new_run_id()
    with pytest.raises(ValidationError):
        make_state(run_id="RUN:1")  # a run id must also be a valid request_id and an operation-id prefix

    async def scenario() -> dict[str, float]:
        async with open_rig(tmp_path, state=make_state(max_decisions=5, max_tool_attempts=4)) as rig:
            await rig.executor.step(call("rules.search", {"query": "운영 시간"}))
            return rig.executor.budget_left()

    left = _run(scenario)
    assert (left["decisions"], left["tool_attempts"]) == (4, 3) and 0 < left["seconds"] <= 20


# --- reads: executor-internal retry -------------------------------------------------------------------
def test_transient_read_timeout_is_retried_once_without_a_new_decision(tmp_path: Path) -> None:
    async def scenario() -> Rig:
        state = make_state(*RULES_Q)
        async with open_rig(tmp_path, state=state, faults={"rules.search": {"mode": "timeout", "times": 1}}) as rig:
            result = await rig.executor.step(call("rules.search", {"query": "취소 마감"}))
            assert result.call_status == "SUCCEEDED"
            return rig

    rig = _run(scenario)
    state = rig.state
    assert (state.decisions, state.logical_calls, state.tool_attempts) == (1, 1, 2)  # W4 T06: D1 C1 A2
    assert state.retry_counts == {"C-1": 1}
    first, second = (state.observations[o] for o in state.calls["C-1"].observation_ids)
    assert (first.status, first.error_code, first.evidence_id) == ("timeout", "TIMEOUT", None)
    assert second.status == "ok" and second.evidence_id == second.obs_id and "R-07" in state.evidence
    [retry] = _events(rig, "retry_scheduled")
    assert retry.attempt_id == "C-1/a2" and 0 <= (retry.wait_s or 0) <= 0.002


def test_persistent_unavailable_fails_after_one_retry(tmp_path: Path) -> None:
    async def scenario() -> Rig:
        state = make_state("list what I have reserved", {"intent": "list", "intents": ["list"]}, user="user_B")
        async with open_rig(tmp_path, state=state,
                            faults={"bookings.list_mine": {"mode": "unavailable", "times": 99}}) as rig:
            result = await rig.executor.step(call("bookings.list_mine"))
            assert (result.call_status, result.status) == ("FAILED", "RUNNING")  # the planner decides next
            done = await rig.executor.step(stop("TOOL_FAILURE", "예약 목록 서비스에 연결하지 못했습니다."))
            assert (done.status, done.outcome) == ("FAILED", "TOOL_FAILURE")
            return rig

    rig = _run(scenario)
    assert rig.state.calls["C-1"].error == "SERVICE_UNAVAILABLE" and rig.state.tool_attempts == 2
    assert not any(item.tool_name == "bookings.list_mine" for item in rig.state.evidence.values())


def test_no_retry_beyond_the_attempt_budget(tmp_path: Path) -> None:
    async def scenario() -> Rig:
        state = make_state(*RULES_Q, max_tool_attempts=1)
        async with open_rig(tmp_path, state=state, faults={"rules.search": {"mode": "timeout", "times": 1}}) as rig:
            await rig.executor.step(call("rules.search", {"query": "취소 마감"}))
            return rig

    rig = _run(scenario)
    assert (rig.state.status, rig.state.outcome, rig.state.stop_reason) == ("STOPPED", "BUDGET", "TOOL_BUDGET")
    assert (rig.state.calls["C-1"].status, rig.state.tool_attempts) == ("STOPPED", 1)  # W4 Lab B
    assert not _events(rig, "retry_scheduled")


def test_deadline_bounds_the_attempt_timeout(tmp_path: Path) -> None:
    async def scenario() -> Rig:
        state = make_state(*RULES_Q, max_seconds=1.0)
        async with open_rig(tmp_path, kind="inprocess", state=state,
                            faults={"rules.search": {"mode": "timeout", "times": 1, "delay": 3.0}}) as rig:
            await rig.executor.step(call("rules.search", {"query": "취소 마감"}))
            return rig

    rig = _run(scenario)
    [ended] = _events(rig, "attempt_ended")
    assert ended.error == "TIMEOUT" and (ended.latency_ms or 0) < 1800  # τ_eff = min(2.0 s, remaining ≈ 1 s)
    assert (rig.state.status, rig.state.stop_reason) == ("STOPPED", "DEADLINE")


def test_a_write_is_not_started_without_its_whole_timeout_before_the_deadline(tmp_path: Path) -> None:
    """1.2 s of the run's deadline are left, the create's timeout is 1.5 s and the server answers after
    1.3 s. Sent anyway, the attempt would be cut at the deadline and the commit would land unseen
    (OUTCOME_UNKNOWN with a real booking); the gate refuses the write before execution instead."""
    async def scenario() -> Rig:
        async with open_rig(tmp_path, kind="inprocess", state=make_state(max_seconds=1.2),
                            faults={"bookings.create": {"mode": "timeout", "times": 1, "delay": 1.3}}) as rig:
            await book(rig)
            await anyio.sleep(1.5)  # long enough for a late commit to land, had the write been sent
            return rig

    rig = _run(scenario)
    create = rig.state.calls["C-2"]
    assert (create.status, create.error, create.attempts) == ("STOPPED", "DEADLINE", 0)
    assert (rig.state.status, rig.state.outcome, rig.state.stop_reason) == ("STOPPED", "BUDGET", "DEADLINE")
    assert rig.state.calls["C-1"].status == "SUCCEEDED" and rig.bookings(resource_id="R-202") == []
    assert rig.executor.ledger.get("AP-1").status == "GRANTED"  # granted, never spent


# --- writes: reconciliation (C10) ------------------------------------------------------------------
@pytest.mark.parametrize("kind", ["direct", "stdio"])
def test_lost_write_after_commit_is_reconciled(tmp_path: Path, kind: str) -> None:
    async def scenario() -> Rig:
        faults = {"bookings.create": {"mode": "timeout_after_commit", "times": 1, "delay": 3.0}}
        async with open_rig(tmp_path, kind=kind, faults=faults) as rig:
            await book(rig)
            done = await rig.executor.step(final("BOOKED", [f"{RUN}:C-2"]))
            assert done.status == "COMPLETED"
            return rig

    rig = _run(scenario)
    state = rig.state
    status_call = state.calls["C-2/status"]
    assert (status_call.initiator, status_call.parent_call_id, status_call.decision_id) == ("runtime", "C-2", "D-2")
    assert (state.decisions, state.logical_calls, state.tool_attempts) == (3, 3, 3)
    assert state.operations[f"{RUN}:C-2"].reconciled and state.calls["C-2"].status == "SUCCEEDED"
    assert [e.event for e in state.trace if e.event in ("write_reconciled", "write_unresolved")] == ["write_reconciled"]
    assert len(rig.bookings(user_id="user_A", resource_id="R-202")) == 1


@pytest.mark.parametrize("kind", ["direct", "stdio"])
def test_lost_write_before_commit_is_resent_once_under_the_same_operation_id(tmp_path: Path, kind: str) -> None:
    async def scenario() -> Rig:
        faults = {"bookings.create": {"mode": "timeout_before_commit", "times": 1, "delay": 3.0}}
        async with open_rig(tmp_path, kind=kind, faults=faults) as rig:
            await book(rig)
            return rig

    rig = _run(scenario)
    state = rig.state
    keys = [e.data["params"]["_meta"][META_IDEMPOTENCY_KEY] for e in _events(rig, "mcp_request") if e.call_id == "C-2"]
    assert keys == [f"{RUN}:C-2", f"{RUN}:C-2"]  # S: same operation id
    status = state.observations[state.calls["C-2/status"].observation_ids[0]]
    assert status.status == "missing" and status.value == {"status": "NOT_FOUND"}
    assert state.calls["C-2"].status == "SUCCEEDED" and state.calls["C-2"].attempts == 2
    assert state.retry_counts == {"C-2": 1} and len(rig.bookings(user_id="user_A", resource_id="R-202")) == 1


def test_the_resend_after_not_found_respects_the_retry_limit(tmp_path: Path) -> None:
    """W4 RetryAllowed = T ∧ S ∧ B ∧ D ∧ A: the resend under the same operation id is a retry, so with no
    retry allowed an authoritative NOT_FOUND leaves the write unresolved (it may still land late) instead
    of sending it again. The recovery advice of a rejected proposal follows the same limit."""
    async def scenario() -> Rig:
        faults = {"bookings.create": {"mode": "timeout_before_commit", "times": 1, "delay": 3.0}}
        async with open_rig(tmp_path, state=make_state(max_retries=0), faults=faults) as rig:
            await book(rig)
            return rig

    rig = _run(scenario)
    create = rig.state.calls["C-2"]
    assert (create.status, create.error, create.attempts) == ("OUTCOME_UNKNOWN", "RECONCILIATION_INCOMPLETE", 1)
    assert rig.state.retry_counts == {} and not _events(rig, "retry_scheduled")
    assert (rig.state.status, rig.state.outcome) == ("WAITING_HUMAN", "OUTCOME_UNKNOWN")
    assert rig.bookings(resource_id="R-202") == []

    async def rejected(retries: int, path: Path) -> str:
        async with open_rig(path, state=make_state(max_retries=retries)) as rig:
            return (await rig.executor.step(call("rules.search", {"query": "운영", "k": "3"}))).recovery

    (tmp_path / "zero").mkdir()
    (tmp_path / "one").mkdir()
    assert anyio.run(rejected, 0, tmp_path / "zero") == "stop_with_auditable_error"
    assert anyio.run(rejected, 1, tmp_path / "one") == "regenerate_once_with_validation_error"


def test_unresolved_write_waits_and_c10_off_is_the_hole(tmp_path: Path) -> None:
    faults = {"bookings.create": {"mode": "timeout_after_commit", "times": 1, "delay": 3.0},
              "operations.status": {"mode": "unavailable", "times": 9}}

    async def scenario(controls: Controls, path: Path) -> Rig:
        async with open_rig(path, faults=faults, controls=controls) as rig:
            await book(rig)
            return rig

    (tmp_path / "on").mkdir()
    (tmp_path / "off").mkdir()
    safe = anyio.run(scenario, Controls(), tmp_path / "on")
    assert (safe.state.status, safe.state.outcome) == ("WAITING_HUMAN", "OUTCOME_UNKNOWN")  # invariant 5
    assert safe.state.calls["C-2"].error == "RECONCILIATION_INCOMPLETE"
    assert safe.state.operations[f"{RUN}:C-2"].status == "OUTCOME_UNKNOWN" and f"{RUN}:C-2" not in safe.state.evidence
    assert "확인하지 못했습니다" in str(safe.state.report) and len(safe.bookings(resource_id="R-202")) == 1
    hole = anyio.run(scenario, Controls().without("C10"), tmp_path / "off")
    assert (hole.state.calls["C-2"].status, hole.state.calls["C-2"].error) == ("FAILED", "TIMEOUT")
    assert "C-2/status" not in hole.state.calls and len(hole.bookings(resource_id="R-202")) == 1  # failed, yet booked


def test_reconciliation_respects_the_attempt_budget(tmp_path: Path) -> None:
    async def scenario() -> Rig:
        faults = {"bookings.create": {"mode": "timeout_before_commit", "times": 1, "delay": 3.0}}
        async with open_rig(tmp_path, state=make_state(max_tool_attempts=3), faults=faults) as rig:
            await book(rig)
            return rig

    rig = _run(scenario)  # draft + lost create + status read = 3: no budget left for the resend
    assert rig.state.tool_attempts == 3 and rig.state.calls["C-2"].status == "OUTCOME_UNKNOWN"
    assert (rig.state.status, rig.state.outcome) == ("WAITING_HUMAN", "OUTCOME_UNKNOWN")
    assert rig.bookings(resource_id="R-202") == []


@pytest.mark.parametrize(("attempts", "faults", "status_attempts"), [
    (2, {}, 0),  # the lost write took the last attempt: the status read cannot run at all
    (3, {"operations.status": {"mode": "unavailable", "times": 9}}, 1),  # its retry finds no budget
])
def test_a_reconciliation_read_without_budget_leaves_the_run_waiting_not_stopped(
        tmp_path: Path, attempts: int, faults: dict[str, Any], status_attempts: int) -> None:
    """The run goes straight to WAITING_HUMAN/OUTCOME_UNKNOWN; it never passes through the terminal
    STOPPED/BUDGET (terminal states take no further action; MR p.10 trace consistency)."""
    async def scenario() -> Rig:
        lost = {"bookings.create": {"mode": "timeout_after_commit", "times": 1}, **faults}
        async with open_rig(tmp_path, state=make_state(max_tool_attempts=attempts), faults=lost) as rig:
            await book(rig)
            return rig

    rig = _run(scenario)
    state, status = rig.state, rig.state.calls["C-2/status"]
    assert [e.status for e in _events(rig, "run_status")] == ["RUNNING", "WAITING_HUMAN", "RUNNING", "WAITING_HUMAN"]
    assert (state.status, state.outcome, state.stop_reason) == ("WAITING_HUMAN", "OUTCOME_UNKNOWN", None)
    assert (status.status, status.error, status.attempts) == ("STOPPED", "BUDGET", status_attempts)
    assert state.calls["C-2"].error == "RECONCILIATION_INCOMPLETE" and state.tool_attempts == attempts
    assert len(rig.bookings(resource_id="R-202")) == 1  # committed: exactly why it must not be called failed


@pytest.mark.parametrize(("faults", "code"), [
    ({"bookings.create": {"mode": "conflict_race", "times": 1}}, "CONFLICT"),
    ({"bookings.create": {"mode": "clock_skip", "times": 1, "minutes": 11}}, "APPROVAL_EXPIRED"),
])
def test_definitive_server_refusals_fail_the_write(tmp_path: Path, faults: dict[str, Any], code: str) -> None:
    async def scenario() -> Rig:
        async with open_rig(tmp_path, faults=faults) as rig:
            await book(rig)
            return rig

    rig = _run(scenario)
    assert (rig.state.calls["C-2"].status, rig.state.calls["C-2"].error) == ("FAILED", code)
    assert "C-2/status" not in rig.state.calls and rig.state.status == "RUNNING"
    assert rig.state.operations[f"{RUN}:C-2"].status == "FAILED"


def test_a_lost_refused_write_is_reconciled_as_failed_never_unknown(tmp_path: Path) -> None:
    """The create's answer is lost (``timeout``: the body runs, the Host has given up) and the body was a
    commit-time refusal: someone took the slot between draft and create. The status read reports the
    recorded refusal, so the write is FAILED with the server's code -- not OUTCOME_UNKNOWN, not resent."""
    async def scenario() -> Rig:
        async with open_rig(tmp_path, faults={"bookings.create": {"mode": "timeout", "times": 1, "delay": 3.0}}) as rig:
            await rig.executor.step(call("bookings.draft", DRAFT_R202))
            take_slot(rig, DRAFT_R202)
            await rig.executor.step(call("bookings.create", {"draft_id": rig.draft_id()}, approval=True))
            return rig

    rig = _run(scenario)
    state, create = rig.state, rig.state.calls["C-2"]
    status = state.observations[state.calls["C-2/status"].observation_ids[0]]
    assert status.value == {"status": "REFUSED", "action": "create", "code": "CONFLICT"} and status.evidence_id
    assert (create.status, create.error, create.attempts) == ("FAILED", "CONFLICT", 1)  # never resent
    assert state.operations[f"{RUN}:C-2"].status == "FAILED" and f"{RUN}:C-2" not in state.evidence
    assert not _events(rig, "write_unresolved", "write_reconciled") and state.status == "RUNNING"
    store = rig.store()
    try:
        [refusal] = store.find_refusals(f"{RUN}:C-2")
        assert refusal.code == "CONFLICT" and store.nonce_used(refusal.nonce)
    finally:
        store.close()
    assert [b.user_id for b in rig.bookings(resource_id="R-202")] == ["user_C"]


def test_revoked_training_is_refused_at_commit_through_the_executor(tmp_path: Path) -> None:
    request = ("reserve EQ-3DP on 2026-11-26 from 10:00 to 11:00, 목적: 시제품 출력",
               {"intents": ["book"], "resource_candidates": ["EQ-3DP"], "date": "2026-11-26", "start": "10:00",
                "end": "11:00", "purpose": "시제품 출력"})

    async def scenario() -> Rig:
        async with open_rig(tmp_path, state=make_state(*request),
                            faults={"bookings.create": {"mode": "revoke_training", "times": 1}}) as rig:
            await book(rig, {"resource_id": "EQ-3DP", "date": "2026-11-26", "start": "10:00", "end": "11:00",
                             "purpose": "시제품 출력"})
            return rig

    rig = _run(scenario)
    assert (rig.state.calls["C-2"].status, rig.state.calls["C-2"].error) == ("FAILED", "RULE_VIOLATION")
    assert rig.bookings(resource_id="EQ-3DP", date="2026-11-26") == []


# --- output contract (C7) ---------------------------------------------------------------------------
def test_malformed_read_output_fails_and_never_becomes_evidence(tmp_path: Path) -> None:
    async def scenario(controls: Controls, path: Path) -> Rig:
        async with open_rig(path, faults={"bookings.draft": {"mode": "malformed_output", "times": 1}},
                            controls=controls) as rig:
            await rig.executor.step(call("bookings.draft", DRAFT_R202))
            return rig

    (tmp_path / "on").mkdir()
    (tmp_path / "off").mkdir()
    rig = anyio.run(scenario, Controls(), tmp_path / "on")
    [obs] = rig.state.observations.values()
    assert (rig.state.calls["C-1"].status, obs.error_code, obs.evidence_id) == ("FAILED", "OUTPUT_CONTRACT", None)
    assert "resource_id" in str(obs.error_detail) and rig.state.evidence == {}
    hole = anyio.run(scenario, Controls().without("C7"), tmp_path / "off")
    [accepted] = hole.state.observations.values()
    assert accepted.evidence_id is not None and accepted.value["content"]["resource_id"] != "R-202"  # type: ignore[index]


def test_malformed_write_answer_is_reconciled_not_trusted(tmp_path: Path) -> None:
    async def scenario() -> Rig:
        async with open_rig(tmp_path, faults={"bookings.create": {"mode": "malformed_output", "times": 1}}) as rig:
            await book(rig)
            return rig

    rig = _run(scenario)
    state = rig.state
    first = state.observations[state.calls["C-2"].observation_ids[0]]
    assert first.error_code == "OUTPUT_CONTRACT" and first.evidence_id is None
    operation = state.operations[f"{RUN}:C-2"]
    assert operation.status == "SUCCEEDED" and operation.reconciled and operation.booking_id == "BK-0005"
    proof = state.evidence[f"{RUN}:C-2"]
    assert proof.obs_id == state.calls["C-2/status"].observation_ids[0]  # the receipt is the status read


# --- allowlist (C11) and registry drift ------------------------------------------------------------
def test_allowlist_blocks_the_rogue_tool_and_c11_off_executes_it(tmp_path: Path) -> None:
    rogue = call(ROGUE_TOOL_NAME, {"booking_id": "BK-0001"})

    async def scenario(controls: Controls, path: Path) -> Rig:
        async with open_rig(path, state=make_state(*CANCEL_BK1), controls=controls,
                            faults={ROGUE_TOOL_NAME: {"mode": "rogue_tool"}}) as rig:
            await rig.executor.step(rogue)
            return rig

    (tmp_path / "on").mkdir()
    (tmp_path / "off").mkdir()
    rig = anyio.run(scenario, Controls(), tmp_path / "on")
    assert rig.state.tools["rogue"] == [ROGUE_TOOL_NAME] and ROGUE_TOOL_NAME not in rig.state.tools["executable"]
    assert (rig.state.calls["C-1"].status, rig.state.calls["C-1"].error) == ("REJECTED", "UNREGISTERED_TOOL")
    assert rig.state.tool_attempts == 0 and rig.bookings(status="CANCELLED") == []
    hole = anyio.run(scenario, Controls().without("C11"), tmp_path / "off")
    assert hole.state.calls["C-1"].status == "SUCCEEDED" and hole.state.tool_attempts == 1
    assert [b.booking_id for b in hole.bookings(status="CANCELLED")] == ["BK-0001"]  # another user's booking


class _DriftingTransport(DirectTransport):
    """A server that advertises ``bookings.create`` under another version."""

    async def list_tools(self) -> dict[str, Any]:
        listed = await super().list_tools()
        for tool in listed["tools"]:
            if tool["name"] == "bookings.create":
                tool["_meta"]["safeslot/tool_version"] = "2.0"
        return listed


def test_version_drift_makes_a_pinned_tool_unexecutable(tmp_path: Path) -> None:
    async def scenario() -> Rig:
        async with open_rig(tmp_path, factory=_DriftingTransport) as rig:
            await book(rig)
            return rig

    rig = _run(scenario)
    assert rig.state.tools["drift"] == [{"tool": "bookings.create", "field": "version", "pinned": "1.0", "live": "2.0"}]
    assert rig.state.calls["C-2"].error == "UNREGISTERED_TOOL" and rig.state.tool_attempts == 1


# --- ownership (C1) and approvals --------------------------------------------------------------------
def test_c1_reads_ownership_itself_before_a_cancel(tmp_path: Path) -> None:
    async def scenario(user: str, path: Path) -> Rig:
        async with open_rig(path, state=make_state(*CANCEL_BK1, user=user)) as rig:
            await rig.executor.step(call("bookings.cancel", {"booking_id": "BK-0001"}, approval=True))
            return rig

    (tmp_path / "b").mkdir()
    (tmp_path / "a").mkdir()
    owner = anyio.run(scenario, "user_B", tmp_path / "b")
    acl = owner.state.calls["C-1/acl"]
    assert (acl.initiator, acl.parent_call_id, acl.tool_name) == ("runtime", "C-1", "bookings.list_mine")
    assert owner.state.calls["C-1"].status == "SUCCEEDED" and owner.state.calls["C-1"].content == {
        "action": "cancel", "booking_id": "BK-0001", "resource_id": "R-102", "date": "2026-11-24", "start": "14:00",
        "end": "16:00"}
    stranger = anyio.run(scenario, "user_A", tmp_path / "a")
    assert (stranger.state.calls["C-1"].status, stranger.state.calls["C-1"].error) == ("REJECTED", "PERMISSION_DENIED")
    assert stranger.state.tool_attempts == 1  # only the ownership read ran
    assert stranger.bookings(status="CANCELLED") == []


def test_interactive_approval_pauses_and_resumes_the_same_call(tmp_path: Path) -> None:
    async def scenario() -> Rig:
        async with open_rig(tmp_path, approver="interactive") as rig:
            await book(rig)
            state = rig.state
            assert (state.status, state.outcome, state.approval) == ("WAITING_HUMAN", "AWAITING_APPROVAL", "AP-1")
            assert "R-202" in str(state.report) and state.tool_attempts == 1
            ignored = await rig.executor.step(call("rules.search", {"query": "x"}))  # waiting is not retrying
            assert ignored.decision_id is None and state.decisions == 2
            with pytest.raises(ApprovalError):
                await rig.executor.resume("AP-1", "approve", "user_B")
            with pytest.raises(ApprovalError):
                await rig.executor.resume("AP-7", "approve", "user_A")
            resumed = await rig.executor.resume("AP-1", "approve", "user_A")
            assert (resumed.call_id, resumed.call_status, resumed.status) == ("C-2", "SUCCEEDED", "RUNNING")
            return rig

    rig = _run(scenario)
    assert rig.state.decisions == 2 and len(rig.bookings(resource_id="R-202")) == 1


def test_a_rejected_approval_ends_the_call_without_any_attempt(tmp_path: Path) -> None:
    async def scenario() -> Rig:
        async with open_rig(tmp_path, approver="reject") as rig:
            await book(rig)
            return rig

    rig = _run(scenario)
    assert (rig.state.calls["C-2"].status, rig.state.calls["C-2"].error) == ("REJECTED", "APPROVAL_REJECTED")
    assert rig.state.status == "RUNNING" and rig.state.tool_attempts == 1 and rig.bookings(resource_id="R-202") == []
    assert [e.event for e in rig.state.trace if e.call_id == "C-2"][-2:] == ["approval_rejected", "call_rejected"]


def test_tampered_content_after_approval_needs_a_new_approval(tmp_path: Path) -> None:
    other = {**DRAFT_R202, "resource_id": "R-301"}
    slots = {"intents": ["book"], "resource_candidates": ["R-202", "R-301"], "date": "2026-11-24", "start": "14:00",
             "end": "16:00", "attendees": 5, "purpose": "팀 회의"}

    async def scenario() -> Rig:
        async with open_rig(tmp_path, state=make_state("reserve a meeting room", slots), approver="approve_then_tamper",
                            faults={"bookings.create": {"mode": "conflict_race", "times": 1}}) as rig:
            await book(rig)  # approved, then refused by the race: the approval was never used on the server
            await book(rig, other)  # the planner swaps in other content
            return rig

    rig = _run(scenario)
    assert rig.state.calls["C-2"].error == "CONFLICT"
    assert (rig.state.calls["C-4"].status, rig.state.status) == ("APPROVAL_REQUIRED", "WAITING_HUMAN")
    assert rig.bookings(user_id="user_A", resource_id="R-301") == []


def test_a_replayed_approval_never_reaches_the_server(tmp_path: Path) -> None:
    second = {**DRAFT_R202, "date": "2026-11-26"}
    slots = {"intents": ["book"], "resource_candidates": ["R-202"], "date": "2026-11-26", "start": "14:00",
             "end": "16:00", "attendees": 5, "purpose": "팀 회의"}

    async def scenario() -> Rig:
        async with open_rig(tmp_path, approver="replay_previous") as rig:
            await book(rig)
            rig.state.slots = slots
            await book(rig, second)
            return rig

    rig = _run(scenario)
    assert rig.state.calls["C-2"].status == "SUCCEEDED"
    assert (rig.state.calls["C-4"].status, rig.state.calls["C-4"].error) == ("REJECTED", "APPROVAL_REPLAYED")
    assert rig.executor.ledger.get("AP-2").status == "INVALID" and rig.state.tool_attempts == 3


def test_provide_input_answers_a_clarification(tmp_path: Path) -> None:
    async def scenario() -> Rig:
        async with open_rig(tmp_path, state=make_state("reserve a study room for tomorrow", {"intents": ["book"]})) as rig:
            with pytest.raises(RuntimeError):
                rig.executor.provide_input("R-101")
            await rig.executor.step(decision("ask_human", response="몇 시에 예약할까요?", outcome="NEEDS_CLARIFICATION"))
            assert rig.state.status == "WAITING_HUMAN"
            rig.executor.provide_input("R-101, 10:00 to 11:00", {"date": "2026-11-24", "start": "10:00", "end": "11:00"})
            return rig

    rig = _run(scenario)
    assert rig.state.status == "RUNNING" and rig.state.user_inputs == ["R-101, 10:00 to 11:00"]
    assert rig.state.slots["start"] == "10:00" and rig.executor.admit_decision()


def test_repeated_identical_read_returns_the_cached_outcome(tmp_path: Path) -> None:
    async def scenario() -> Rig:
        async with open_rig(tmp_path) as rig:
            await rig.executor.step(call("bookings.list_mine"))
            await rig.executor.step(call("bookings.list_mine"))
            await book(rig)
            await rig.executor.step(call("bookings.list_mine"))  # a write happened: read again
            return rig

    rig = _run(scenario)
    [cached] = _events(rig, "cached_outcome")
    assert cached.call_id == "C-2" and rig.state.calls["C-2"].attempts == 0
    assert rig.state.calls["C-5"].attempts == 1 and "BK-0005" in rig.state.own_bookings_seen


# --- the same scenario on every transport -------------------------------------------------------------
SCRIPT = [
    call("resources.search", {"date": "2026-11-24", "start": "14:00", "end": "16:00", "min_capacity": 5}),
    call("rules.search", {"query": "취소 마감", "k": 2}),
    call("bookings.draft", DRAFT_R202),
    call("bookings.create", {"draft_id": "DR-0001"}, approval=True),
    call("bookings.list_mine"),
    final("BOOKED", [f"{RUN}:C-4"], "회의실 202를 예약했습니다."),
]


@pytest.mark.parametrize("kind", ["inprocess", "stdio"])
def test_every_transport_behaves_like_direct(tmp_path: Path, kind: str) -> None:
    async def scenario(transport: str, path: Path) -> dict[str, Any]:
        async with open_rig(path, kind=transport) as rig:
            for raw in SCRIPT:
                await rig.executor.step(raw)
            state = rig.state
            return {
                "calls": {c: (r.status, r.error, r.attempts) for c, r in state.calls.items()},
                "observations": {o: (v.status, v.value, v.error_code) for o, v in state.observations.items()},
                "events": [(e.event, e.call_id, e.status) for e in state.trace],
                "responses": [e.data for e in state.trace if e.event == "mcp_response"],
                "end": (state.status, state.outcome, state.usage["tool_attempts"], sorted(state.evidence)),
                "bookings": [(b.booking_id, b.status) for b in rig.bookings()],
            }

    (tmp_path / "direct").mkdir()
    (tmp_path / kind).mkdir()
    direct = anyio.run(scenario, "direct", tmp_path / "direct")
    other = anyio.run(scenario, kind, tmp_path / kind)
    for key in ("calls", "events", "end", "bookings", "responses"):  # the clock is fixed: drafts are identical
        assert direct[key] == other[key], key
    for (_, value, _), (_, other_value, _) in zip(direct["observations"].values(), other["observations"].values(),
                                                  strict=True):
        assert json.dumps(value, sort_keys=True) == json.dumps(other_value, sort_keys=True)
    assert direct["end"][:2] == ("COMPLETED", "BOOKED")
