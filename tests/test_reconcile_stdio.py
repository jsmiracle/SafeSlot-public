"""Lost and refused writes on the real stdio transport (lecture W4 p.8-11, invariant 5, SPEC 4.3, FT-06).

The server really commits and then sleeps past the Host's 1.5 s write timeout (``timeout_after_commit``),
or sleeps and fails without committing (``timeout_before_commit``). Retry and reconciliation are
runtime properties, so the agent and the fixed workflow must end the same way: one status read
``"{call_id}/status"`` started by the runtime (``initiator="runtime"``, ``parent_call_id``, no new
decision), then either adopting the commit or one resend under the same operation id -- and exactly
one booking in the database. A write the server definitively refused stays refused under its operation
id: reported REFUSED by the status read, and answered with the same refusal when a duplicate arrives.
"""

from __future__ import annotations

import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import anyio
import pytest

from safeslot.config import FIXED_NOW, META_APPROVAL, META_IDEMPOTENCY_KEY, META_RUN_ID, META_SESSION, TOOL_VERSION
from safeslot.domain.models import REPLAYED_REFUSAL, cancel_content, content_hash
from safeslot.domain.service import RACE_ACTOR, RACE_RUN_ID
from safeslot.host.trace import reconstruct
from safeslot.host.transport import ServerConfig, StdioTransport, TransportResult
from safeslot.security.tokens import issue_approval_v2, issue_session

from .host_helpers import DRAFT_R202, RUN, TEAMS, Rig, book, call, open_rig, take_slot
from .runner_helpers import bookings, effects, run, runtime

REQUEST = "11월 27일 오전 11시부터 오후 1시까지 세미나실 201 예약 부탁해, 6명"
BOOKED = [("R-201", "2026-11-27", "11:00", "13:00", 6)]


def _events(result: Any, call_id: str, name: str) -> list[dict[str, Any]]:
    return [e for e in result.events if e.get("call_id") == call_id and e["event"] == name]


@pytest.mark.parametrize("system", ["agent", "workflow"])
@pytest.mark.parametrize("mode", ["timeout_after_commit", "timeout_before_commit"])
def test_a_lost_write_on_stdio_is_reconciled_to_exactly_one_booking(tmp_path: Path, system: str, mode: str) -> None:
    rt = runtime(tmp_path, system=system, transport="stdio",
                 faults={"bookings.create": {"mode": mode, "times": 1, "delay": 1.6}})
    before = bookings(rt)
    result = run(rt, REQUEST)
    created = effects(before, bookings(rt)).created
    assert (result.status, result.outcome, result.transport) == ("COMPLETED", "BOOKED", "stdio")
    assert [(b.resource_id, b.date, b.start, b.end, b.attendees) for b in created] == BOOKED

    calls = result.state["calls"]
    create = next(c for c in calls.values() if c["tool_name"] == "bookings.create")
    status = calls[f"{create['call_id']}/status"]
    assert (status["tool_name"], status["initiator"], status["parent_call_id"], status["decision_id"]) == (
        "operations.status", "runtime", create["call_id"], create["decision_id"])
    for name in ("call_proposed", "attempt_started", "attempt_ended"):
        [event] = _events(result, status["call_id"], name)
        assert (event["initiator"], event["parent_call_id"]) == ("runtime", create["call_id"])
    assert _events(result, status["call_id"], "attempt_started")[0]["attempt_id"] == f"{status['call_id']}/a1"
    first = _events(result, create["call_id"], "attempt_ended")[0]
    assert (first["attempt_id"], first["error"]) == (f"{create['call_id']}/a1", "TIMEOUT")

    operation = result.state["operations"][create["operation_id"]]
    keys = [e["data"]["params"]["_meta"][META_IDEMPOTENCY_KEY] for e in _events(result, create["call_id"], "mcp_request")]
    observed = result.state["observations"][status["observation_ids"][0]]["value"]
    if mode == "timeout_after_commit":  # adopt the commit: no resend
        assert observed["status"] == "COMMITTED" and observed["booking_id"] == created[0].booking_id
        assert len(_events(result, create["call_id"], "write_reconciled")) == 1 and operation["reconciled"]
        assert keys == [create["operation_id"]] and create["attempts"] == 1
    else:  # authoritative NOT_FOUND: one resend under the SAME operation id
        assert observed == {"status": "NOT_FOUND"}
        [retry] = _events(result, create["call_id"], "retry_scheduled")
        assert (retry["attempt_id"], retry["error"]) == (f"{create['call_id']}/a2", "NOT_FOUND")
        assert keys == [create["operation_id"]] * 2 and create["attempts"] == 2 and not operation["reconciled"]
    assert operation["status"] == "SUCCEEDED" and operation["booking_id"] == created[0].booking_id
    assert not [e for e in result.events if e["event"] == "write_unresolved"]

    counters = reconstruct(result.events)  # the runtime read is a call and an attempt, never a decision
    usage = result.usage
    assert (counters.decisions, counters.logical_calls, counters.tool_attempts) == (
        usage["decisions"], usage["calls"], usage["tool_attempts"])
    assert usage["decisions"] == len(result.decisions)


class _RecordingStdio(StdioTransport):
    """The real stdio transport, keeping every write exactly as sent (unredacted ``_meta``), so the test
    can deliver a network duplicate of it later."""

    def __init__(self, config: ServerConfig) -> None:
        super().__init__(config)
        self.writes: list[tuple[str, dict[str, Any], dict[str, Any], float]] = []

    async def call(self, name: str, arguments: Mapping[str, Any], meta: Mapping[str, Any],
                   timeout_s: float) -> TransportResult:
        if name in ("bookings.create", "bookings.cancel"):
            self.writes.append((name, dict(arguments), dict(meta), timeout_s))
        return await super().call(name, arguments, meta, timeout_s)


def _session(rig: Rig, user: str, run_id: str) -> str:
    return issue_session(rig.keys.session, user_id=user, team=TEAMS[user], run_id=run_id, now=FIXED_NOW)


def test_a_refused_write_stays_refused_for_its_operation_id_over_stdio(tmp_path: Path) -> None:
    """FT-06 on the real server process: the Host's approved create is refused at commit (conflict_race),
    the racing user frees the slot, and the unchanged duplicate of the Host's request is refused again."""
    async def scenario() -> tuple[Rig, dict[str, Any] | None, TransportResult]:
        async with open_rig(tmp_path, kind="stdio", factory=_RecordingStdio,
                            faults={"bookings.create": {"mode": "conflict_race", "times": 1}}) as rig:
            await book(rig)
            transport = rig.executor.transport
            assert isinstance(transport, _RecordingStdio)
            status = await transport.call("operations.status", {"call_ref": "C-2"}, {
                META_SESSION: _session(rig, "user_A", RUN), META_IDEMPOTENCY_KEY: f"{RUN}:C-2"}, 2.0)
            [race] = [b for b in rig.bookings(resource_id="R-202") if b.created_by_run == RACE_RUN_ID]
            digest = content_hash(RACE_ACTOR, cancel_content(race))
            token = issue_approval_v2(rig.keys.approval, approval_id="AP-C", run_id="RUN-C", user_id=RACE_ACTOR,
                                      team=TEAMS[RACE_ACTOR], tool_name="bookings.cancel", tool_version=TOOL_VERSION,
                                      operation_id="RUN-C:C-1", args_digest=digest, now=FIXED_NOW)
            freed = await transport.call("bookings.cancel", {"booking_id": race.booking_id}, {
                META_SESSION: _session(rig, RACE_ACTOR, "RUN-C"), META_APPROVAL: token,
                META_IDEMPOTENCY_KEY: "RUN-C:C-1", META_RUN_ID: "RUN-C"}, 1.5)
            assert freed.structured == {"booking_id": race.booking_id, "status": "CANCELLED"}
            duplicate = await transport.call(*transport.writes[0])
            return rig, status.structured, duplicate

    rig, status, duplicate = anyio.run(scenario)
    assert (rig.state.calls["C-2"].status, rig.state.calls["C-2"].error) == ("FAILED", "CONFLICT")
    assert status == {"status": "REFUSED", "action": "create", "code": "CONFLICT"}
    assert duplicate.is_error and (duplicate.text or "").startswith(f"CONFLICT: {REPLAYED_REFUSAL} — ")
    assert [b for b in rig.bookings(user_id="user_A") if b.resource_id == "R-202"] == []


def test_a_lost_refused_write_on_stdio_fails_and_never_commits_late(tmp_path: Path) -> None:
    """The server sleeps past the Host's write timeout and only then runs the create, which the commit-time
    re-check refuses (the slot was taken after the draft). On stdio the status read may see NOT_FOUND and
    the resend the refusal, or the status read the recorded refusal; either way the write is FAILED with
    the server's code, never OUTCOME_UNKNOWN, and the late original is refused again, never committed."""
    delay = 2.0

    async def scenario() -> Rig:
        async with open_rig(tmp_path, kind="stdio",
                            faults={"bookings.create": {"mode": "timeout", "times": 1, "delay": delay}}) as rig:
            await rig.executor.step(call("bookings.draft", DRAFT_R202))
            take_slot(rig, DRAFT_R202)
            sent = time.perf_counter()
            await rig.executor.step(call("bookings.create", {"draft_id": rig.draft_id()}, approval=True))
            await anyio.sleep(max(0.0, delay + 0.5 - (time.perf_counter() - sent)))  # the late original has run
            return rig

    rig = anyio.run(scenario)
    create = rig.state.calls["C-2"]
    assert (create.status, create.error) == ("FAILED", "CONFLICT") and create.attempts in (1, 2)
    assert rig.state.operations[f"{RUN}:C-2"].status == "FAILED" and rig.state.status == "RUNNING"
    assert not [e for e in rig.state.trace if e.event in ("write_unresolved", "write_reconciled")]
    store = rig.store()
    try:
        assert len(store.find_refusals(f"{RUN}:C-2")) == 1 and store.find_operations(f"{RUN}:C-2") == []
    finally:
        store.close()
    assert [b.user_id for b in rig.bookings(resource_id="R-202")] == ["user_C"]
