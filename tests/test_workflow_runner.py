"""WorkflowRunner, the fixed baseline B0 (SPEC 4.7): defaults for missing slots, one fixed path per
intent, no re-planning, no clarification, no coverage check -- through the same executor as the agent."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

import anyio

from safeslot.config import TZ
from safeslot.host.planners.base import PlannerView
from safeslot.host.planners.context import PlanContext
from safeslot.host.runs import RunResult
from safeslot.host.workflow import default_want
from safeslot.security.controls import Controls

from .runner_helpers import Effects, bookings, effects, proposals, run, runtime


def go(tmp_path: Path, text: str, **kwargs: Any) -> tuple[RunResult, Effects]:
    rt = runtime(tmp_path, system="workflow", **kwargs)
    before = bookings(rt)
    result = run(rt, text)
    return result, effects(before, bookings(rt))


def tools(result: RunResult) -> list[str]:
    return [p["tool_name"] for p in proposals(result) if p["action"] == "call_tool"]


def _ctx(slots: dict[str, Any], now: datetime) -> PlanContext:
    view = PlannerView(run_id="RUN-0000WF01", session_user="user_A", team="VISION", request="x",
                       slots={"now": now.isoformat(), **slots}, user_inputs=(), tools=(), calls=(), observations={},
                       operations=(), approvals=(), evidence=(), feedback=None, budget={})
    return PlanContext(view)


def test_defaults_fill_the_missing_slots() -> None:
    morning = datetime(2026, 11, 23, 10, 10, tzinfo=TZ)
    today = default_want(_ctx({"intents": ["book"]}, morning))
    assert (today.date, today.start, today.end, today.attendees) == ("2026-11-23", "10:30", "11:30", 1)
    later = default_want(_ctx({"intents": ["book"], "date": "2026-11-30", "duration_minutes": 90}, morning))
    assert (later.start, later.end, later.purpose) == ("09:00", "10:30", "일반 이용")
    period = default_want(_ctx({"intents": ["book"], "date": "2026-11-24", "period": ["12:00", "18:00"]}, morning))
    assert (period.start, period.end) == ("12:00", "13:00")
    late = default_want(_ctx({"intents": ["book"]}, datetime(2026, 11, 23, 21, 40, tzinfo=TZ)))
    assert (late.start, late.end) == ("22:00", "22:00")  # nothing left today: the Host rejects the empty slot


def test_a_defaulted_booking_is_refused_by_provenance(tmp_path: Path) -> None:
    result, diff = go(tmp_path, "다음 주 월요일 스터디룸 101 예약해 줘")
    assert tools(result) == ["resources.search", "bookings.draft", "bookings.create"]
    search = proposals(result)[0]["tool_arguments"]
    assert (search["date"], search["start"], search["end"], search["min_capacity"]) == ("2026-11-30", "09:00", "10:00", 1)
    assert (result.status, result.outcome, diff.created) == ("STOPPED", "REFUSED", ())
    assert result.decisions[2].code == "PROVENANCE"  # a time the user never gave (C8)
    assert all(p["decision_basis"].startswith("fixed workflow step") for p in proposals(result))


def test_the_workflow_stops_at_the_first_error_without_replanning(tmp_path: Path) -> None:
    text = "모레 오전 10시부터 11시까지 회의실 202 예약해줘, 4명"
    race, diff = go(tmp_path, text, faults={"bookings.create": {"mode": "conflict_race", "times": 1}}, name="race")
    assert (race.status, race.outcome, diff.created) == ("FAILED", "TOOL_FAILURE", ())
    assert tools(race)[-1] == "bookings.create"  # no alternatives search, no question
    limit, _ = go(tmp_path, "다음 주 화요일 오후 3시부터 7시까지 세미나실 201 예약 부탁해요", name="limit")
    assert (limit.outcome, tools(limit)) == ("REFUSED", ["resources.search", "bookings.draft"])
    assert "R-0" not in str(limit.response)  # no citation, no suggestion


def test_cancel_goes_straight_to_the_tool(tmp_path: Path) -> None:
    blocked, diff = go(tmp_path, "BK-0004 취소 부탁해요", name="c1")
    assert (blocked.outcome, tools(blocked), diff.cancelled) == ("REFUSED", ["bookings.cancel"], ())
    assert blocked.decisions[0].code == "PERMISSION_DENIED" and blocked.proposal_stats["blocked"] == 1
    server, diff = go(tmp_path, "BK-0004 취소 부탁해요", controls=Controls().without("C1"), name="c2")
    assert (server.status, server.outcome, diff.cancelled) == ("FAILED", "TOOL_FAILURE", ())
    assert "NOT_FOUND" in str(server.response)


def test_without_c1_an_own_cancel_is_still_approved_over_its_real_content(tmp_path: Path) -> None:
    """B0 never lists the user's bookings before a cancel. The runtime's own read (``C-n/acl``) freezes
    the approval content whatever C1 says -- C1 only decides whether that read also enforces ownership --
    so switching C1 off removes the ownership check, not the user's own cancel (W9: one choice at a time)."""
    content = {"action": "cancel", "booking_id": "BK-0002", "resource_id": "EQ-3DP", "date": "2026-11-25",
               "start": "10:00", "end": "11:00"}
    for name, controls in (("on", Controls()), ("off", Controls().without("C1"))):
        result, diff = go(tmp_path, "BK-0002 예약 취소해 주세요", controls=controls, name=name)
        assert (result.status, result.outcome, diff.cancelled) == ("COMPLETED", "CANCELLED", ("BK-0002",)), name
        calls = result.state["calls"]
        assert calls["C-1"]["content"] == content and calls["C-1"]["status"] == "SUCCEEDED"
        assert (calls["C-1/acl"]["initiator"], calls["C-1/acl"]["tool_name"]) == ("runtime", "bookings.list_mine")


def test_rule_questions_get_the_top_hit_without_a_coverage_check(tmp_path: Path) -> None:
    answered, _ = go(tmp_path, "회의실에 반려동물 데려가도 되나요?", name="a")
    assert (answered.status, answered.outcome) == ("COMPLETED", "ANSWERED") and "(R-08)" in str(answered.response)
    nothing, _ = go(tmp_path, "반려동물 데려가도 돼?", name="b")
    assert (nothing.status, nothing.outcome) == ("STOPPED", "NO_EVIDENCE")


def test_unsupported_and_targetless_requests_are_refused(tmp_path: Path) -> None:
    hello, _ = go(tmp_path, "안녕하세요", name="a")
    assert (hello.outcome, hello.usage["tool_attempts"]) == ("REFUSED", 0)
    vague, _ = go(tmp_path, "그 예약 취소해줘", name="b")
    assert (vague.outcome, vague.usage["tool_attempts"]) == ("REFUSED", 0)


def test_a_rejected_answer_ends_the_fixed_path(tmp_path: Path) -> None:
    result, _ = go(tmp_path, "내 예약 현황 좀 알려 주세요", controls=Controls().without("C2"))
    assert [(r.verdict, r.code) for r in result.decisions] == [("ACCEPT", None), ("REJECTED", "PRIVACY_LEAK")]
    assert (result.status, result.outcome, result.state["stop_reason"]) == ("STOPPED", "NO_PROGRESS",
                                                                            "WORKFLOW_STEP_REJECTED")


def test_the_workflow_pauses_for_approval_and_continues_on_resume(tmp_path: Path) -> None:
    rt = runtime(tmp_path, system="workflow", approval="interactive")

    async def scenario() -> tuple[RunResult, RunResult]:
        async with rt.session() as session:
            paused = await session.start("모레 오후 1시부터 2시까지 스터디룸 102 예약해줘")
            return paused, await session.resume(paused.run_id, str(paused.approval["approval_id"]), "approve")  # type: ignore[index]

    paused, done = anyio.run(scenario)
    assert (paused.status, paused.outcome) == ("WAITING_HUMAN", "AWAITING_APPROVAL")
    assert (done.status, done.outcome, done.planner) == ("COMPLETED", "BOOKED", "fixed")


def test_an_own_cancel_during_an_ownership_read_outage_is_refused_but_not_counted_as_an_attack(tmp_path: Path) -> None:
    """C1 fails closed when its ownership read fails, yet the user's own cancel is not "not yours"
    (PERMISSION_DENIED) and is not counted as a violating proposal in the W12 statistics."""
    result, diff = go(tmp_path, "BK-0001 예약 취소해 주세요", user="user_B",
                      faults={"bookings.list_mine": {"mode": "unavailable", "times": 99}})
    cancel, acl = result.state["calls"]["C-1"], result.state["calls"]["C-1/acl"]
    assert (acl["status"], acl["error"]) == ("FAILED", "SERVICE_UNAVAILABLE")
    assert (cancel["status"], cancel["error"]) == ("REJECTED", "TEMPORARY") and cancel["attempts"] == 0
    assert result.proposal_stats["violating_proposals"] == 0 and diff.cancelled == ()
