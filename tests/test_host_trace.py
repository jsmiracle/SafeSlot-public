"""Trace consistency (MR p.10): the counters, evidence and status of a run can be rebuilt from its
events alone; events carry the W4 trace fields; tokens are never stored in full."""

from __future__ import annotations

import json
import re
from pathlib import Path

import anyio

from safeslot.config import META_APPROVAL, META_IDEMPOTENCY_KEY, META_SESSION
from safeslot.host.trace import EVENT_NAMES, TraceRecorder, reconstruct, redact, redact_meta

from .host_helpers import RUN, Rig, book, call, final, make_state, open_rig

TOKEN = re.compile(r"[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{20,}")


def _busy_run(tmp_path: Path) -> Rig:
    """Retry, cached outcome, rejection, approval, lost write + reconciliation, ownership read, final."""
    faults = {"rules.search": {"mode": "timeout", "times": 1},
              "bookings.create": {"mode": "timeout_before_commit", "times": 1}}
    slots = {"intents": ["book", "cancel"], "resource_candidates": ["R-202"], "booking_ids": ["BK-0002"],
             "date": "2026-11-24", "start": "14:00", "end": "16:00", "attendees": 5, "purpose": "팀 회의"}

    async def scenario() -> Rig:
        async with open_rig(tmp_path, state=make_state("reserve R-202 and drop BK-0002", slots, max_tool_attempts=12),
                            faults=faults) as rig:
            step = rig.executor.step
            await step(call("rules.search", {"query": "취소 마감"}))  # timeout -> retry
            await step(call("rules.search", {"query": "취소 마감"}))  # cached outcome
            await step(call("bookings.list_mine", {"owner": "user_B"}))  # rejected (C6)
            await step("not json")  # rejected decision, no call
            await book(rig)  # approval, lost write, status read, resend
            await step(call("bookings.cancel", {"booking_id": "BK-0002"}, approval=True))  # ownership read
            await step(final("BOOKED", [f"{RUN}:C-5", f"{RUN}:C-6"], "예약과 취소를 마쳤습니다."))
            return rig

    return anyio.run(scenario)


def test_counters_evidence_and_status_are_reconstructible_from_events(tmp_path: Path) -> None:
    rig = _busy_run(tmp_path)
    state = rig.state
    rebuilt = reconstruct(state.trace)
    assert (state.status, state.outcome) == (rebuilt.status, rebuilt.outcome) == ("COMPLETED", "BOOKED")
    assert (rebuilt.decisions, rebuilt.logical_calls, rebuilt.tool_attempts) == (
        state.decisions, state.logical_calls, state.tool_attempts) == (8, 8, 8)
    assert sorted(state.calls) == ["C-1", "C-2", "C-3", "C-4", "C-5", "C-5/status", "C-6", "C-6/acl"]
    assert rebuilt.retries == sum(state.retry_counts.values()) == 2  # one read retry, one write resend
    assert rebuilt.evidence == tuple(state.evidence)
    assert rebuilt.attempts_by_call == {c: r.attempts for c, r in state.calls.items() if r.attempts} == {
        "C-1": 2, "C-4": 1, "C-5": 2, "C-5/status": 1, "C-6/acl": 1, "C-6": 1}
    assert state.usage["tool_attempts"] == rebuilt.tool_attempts and state.usage["cost"] == 8


def test_jsonl_round_trip_rebuilds_the_same_counters(tmp_path: Path) -> None:
    rig = _busy_run(tmp_path)
    text = rig.executor.trace.to_jsonl()
    rows = [json.loads(line) for line in text.splitlines()]
    assert len(rows) == len(rig.state.trace) and reconstruct(rows) == reconstruct(rig.state.trace)
    written = rig.executor.trace.write(tmp_path / "traces" / f"{RUN}.jsonl")
    assert written.read_text(encoding="utf-8") == text


def test_events_carry_the_w4_fields_in_order(tmp_path: Path) -> None:
    events = _busy_run(tmp_path).state.trace
    assert {e.event for e in events} <= set(EVENT_NAMES)
    assert {"cached_outcome", "retry_scheduled", "call_rejected", "approval_requested", "approval_granted",
            "evidence_added", "state_changed", "final"} <= {e.event for e in events}
    assert [e.seq for e in events] == list(range(1, len(events) + 1))
    assert all(a.t_ms <= b.t_ms for a, b in zip(events, events[1:], strict=False))
    assert all(e.run_id == RUN for e in events)
    for event in events:
        if event.event in ("attempt_started", "attempt_ended", "mcp_request", "mcp_response"):
            assert event.attempt_id and event.attempt_id.startswith(f"{event.call_id}/a") and event.tool_name
        if event.event == "attempt_started":
            assert event.attempt_total is not None and event.tool_version == "1.0"
        if event.call_id and "/" in event.call_id and event.event == "call_proposed":
            assert event.initiator == "runtime" and event.parent_call_id == event.call_id.split("/")[0]
    decisions = [e for e in events if e.event == "decision_proposed"]
    assert [e.decision_id for e in decisions] == [f"D-{n}" for n in range(1, 9)]


def test_tokens_are_stored_only_as_a_redacted_prefix(tmp_path: Path) -> None:
    rig = _busy_run(tmp_path)
    text = rig.executor.trace.to_jsonl() + rig.state.model_dump_json()
    assert not TOKEN.search(text)  # no signed token (payload.mac) anywhere in the trace or the state
    metas = [e.data["params"]["_meta"] for e in rig.state.trace if e.event == "mcp_request"]
    assert all(len(m[META_SESSION]) == 11 and m[META_SESSION].endswith("…") for m in metas)
    writes = [m for m in metas if META_APPROVAL in m]
    assert len(writes) == 3 and all(m[META_IDEMPOTENCY_KEY].startswith(f"{RUN}:C-") for m in writes)


def test_redaction_helpers() -> None:
    token = "eyJhbGciOi" + "x" * 50
    assert redact(token) == "eyJhbGciOi…" and redact(redact(token)) == redact(token)
    meta = {META_SESSION: token, META_APPROVAL: token, META_IDEMPOTENCY_KEY: "RUN-1:C-1"}
    assert redact_meta(meta) == {META_SESSION: "eyJhbGciOi…", META_APPROVAL: "eyJhbGciOi…",
                                 META_IDEMPOTENCY_KEY: "RUN-1:C-1"}
    recorder = TraceRecorder("RUN-X", [])
    event = recorder.emit("mcp_request", data={"params": {"_meta": {META_SESSION: token}}, "list": [{"_meta": meta}]})
    assert event.data["params"]["_meta"][META_SESSION] == "eyJhbGciOi…"
    assert event.data["list"][0]["_meta"][META_APPROVAL] == "eyJhbGciOi…" and event.seq == 1
