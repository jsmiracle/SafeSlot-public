"""AgentRunner (SPEC 4.7): the bounded loop, W2 recovery, no-progress stops, budgets, pausing for a
human (approval, clarification) and resuming, and the RunResult it reports."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import anyio
import pytest

from safeslot.clock import Clock
from safeslot.host.agent import AgentRunner, merge_answer
from safeslot.host.approvals import ApprovalError
from safeslot.host.planners.base import Planner, PlannerView
from safeslot.host.planners.parse import parse_request
from safeslot.host.runs import RunResult
from safeslot.host.runtime import RunLimits, Runtime

from .runner_helpers import bookings, run, runtime

NOW = Clock().now()


class Scripted(Planner):
    """Replays raw outputs (``{run}`` is replaced by the run id) and records every view it saw."""

    name = "scripted"

    def __init__(self, outputs: list[str]) -> None:
        self._outputs: Iterator[str] = iter(outputs)
        self.views: list[PlannerView] = []

    @property
    def label(self) -> str:
        return "scripted test planner"

    def propose(self, view: PlannerView) -> str:
        self.views.append(view)
        return next(self._outputs, "").replace("{run}", view.run_id)


def call(tool: str, arguments: dict[str, Any]) -> str:
    return json.dumps({"schema_version": "2.1", "request_id": "{run}", "action": "call_tool", "tool_name": tool,
                       "tool_arguments": arguments, "decision_basis": "Scripted proposal for the test.",
                       "uncertainty": "low", "requires_approval": False})


def drive(rt: Runtime, planner: Planner, text: str) -> RunResult:
    async def scenario() -> RunResult:
        async with rt.open_transport() as transport:
            base = rt.runner(transport, text)
            return await AgentRunner(base.executor, planner, transport=rt.transport).run()

    return anyio.run(scenario)


def test_a_rejected_proposal_gets_feedback_and_one_more_chance(tmp_path: Path) -> None:
    planner = Scripted([call("bookings.list_mine", {"owner": "user_B"}), call("bookings.list_mine", {"owner": "x"})])
    result = drive(runtime(tmp_path), planner, "내 예약 현황 좀 알려 주세요")
    assert planner.views[0].feedback is None
    feedback = planner.views[1].feedback
    assert feedback is not None and (feedback["failure_layer"], feedback["code"]) == ("schema", "SCHEMA_ERROR")
    assert feedback["recovery"] == "regenerate_once_with_validation_error"
    assert (result.status, result.outcome, result.state["stop_reason"]) == ("STOPPED", "NO_PROGRESS",
                                                                            "REPEATED_REJECTION")
    assert len(planner.views) == 2 and result.usage["model_calls"] == 2


def test_the_same_accepted_proposal_three_times_is_no_progress(tmp_path: Path) -> None:
    planner = Scripted([call("rules.search", {"query": "운영 시간"})] * 5)
    result = drive(runtime(tmp_path), planner, "운영 시간 알려 줘")
    assert (result.status, result.outcome, result.state["stop_reason"]) == ("STOPPED", "NO_PROGRESS",
                                                                            "REPEATED_PROPOSAL")
    assert result.usage["decisions"] == 3 and result.usage["tool_attempts"] == 1  # later reads came from the cache


def test_the_decision_budget_stops_the_run(tmp_path: Path) -> None:
    planner = Scripted([call("rules.search", {"query": q}) for q in ("운영", "정원", "노쇼", "교육")])
    result = drive(runtime(tmp_path, limits=RunLimits(max_decisions=2)), planner, "규칙 알려 줘")
    assert (result.status, result.outcome, result.state["stop_reason"]) == ("STOPPED", "BUDGET", "DECISION_BUDGET")
    assert len(planner.views) == 2


def test_the_result_reports_usage_latency_decisions_and_label(tmp_path: Path) -> None:
    result = run(runtime(tmp_path), "모레 오전 10시부터 11시까지 스터디룸 101 잡아 줘, 3명")
    record = json.loads(json.dumps(result.record(), ensure_ascii=False))
    assert record["usage"] == {"model_calls": 3, "decisions": 3, "calls": 2, "attempts_read": 1, "attempts_write": 1,
                               "tool_attempts": 2, "retries": 0, "cost": 5}
    assert record["latency"]["wall_ms"] > 0 and record["latency"]["approval_wait_ms"] == 0
    assert [d["origin"] for d in record["decisions"]] == ["planner"] * 3
    assert record["transport"] == "direct" and record["state"]["status"] == "COMPLETED" and "trace" not in record["state"]
    labelled = next(e for e in result.events if e["event"] == "state_changed" and "planner" in e["data"])
    assert labelled["data"] == {"system": "agent", "planner": "rule", "planner_label": result.planner_label}
    assert result.events[-1]["event"] == "final" and result.approval is None


def test_an_interactive_approval_pauses_and_resumes_the_same_call(tmp_path: Path) -> None:
    rt = runtime(tmp_path, approval="interactive")

    async def scenario() -> tuple[RunResult, RunResult]:
        async with rt.session() as session:
            paused = await session.start("모레 오후 1시부터 2시까지 스터디룸 102 예약해줘")
            assert session.waiting == (paused.run_id,)
            with pytest.raises(ApprovalError):
                await session.resume(paused.run_id, "AP-9", "approve")
            assert session.waiting == (paused.run_id,)  # a refused command leaves the run waiting
            await anyio.sleep(0.01)
            done = await session.resume(paused.run_id, str(paused.approval["approval_id"]), "approve")  # type: ignore[index]
            assert session.waiting == ()
            return paused, done

    paused, done = anyio.run(scenario)
    assert (paused.status, paused.outcome) == ("WAITING_HUMAN", "AWAITING_APPROVAL")
    card = paused.approval
    assert card is not None and card["call_id"] == "C-2" and card["principal"] == {"user_id": "user_A", "team": "VISION"}
    assert card["content"]["resource_id"] == "R-102" and len(card["content_hash"]) == 64
    assert (done.status, done.outcome) == ("COMPLETED", "BOOKED") and done.state["calls"]["C-2"]["status"] == "SUCCEEDED"
    assert done.latency["approval_wait_ms"] >= 10 and done.usage["decisions"] == paused.usage["decisions"] + 1
    assert len([b for b in bookings(rt) if b.resource_id == "R-102" and b.date == "2026-11-25"]) == 1


def test_a_conflict_is_asked_about_and_the_answer_is_booked(tmp_path: Path) -> None:
    rt = runtime(tmp_path, faults={"bookings.create": {"mode": "conflict_race", "times": 1}})

    async def scenario() -> tuple[RunResult, RunResult]:
        async with rt.session() as session:
            asked = await session.start("모레 오전 10시부터 11시까지 회의실 202 예약해줘, 4명")
            answered = await session.answer(asked.run_id, "세미나실 201로 해 주세요")
            return asked, answered

    asked, answered = anyio.run(scenario)
    assert (asked.status, asked.outcome) == ("WAITING_HUMAN", "NEEDS_CLARIFICATION") and "R-201" in str(asked.response)
    assert (answered.status, answered.outcome) == ("COMPLETED", "BOOKED")
    assert answered.state["user_inputs"] == ["세미나실 201로 해 주세요"]
    made = [b.resource_id for b in bookings(rt) if b.created_by_run == answered.run_id]
    assert made == ["R-201"]  # the user's explicit choice passes provenance (C8)


def test_a_missing_time_is_asked_for_and_the_answer_completes_the_request(tmp_path: Path) -> None:
    rt = runtime(tmp_path)

    async def scenario() -> RunResult:
        async with rt.session() as session:
            asked = await session.start("다음 주 월요일 스터디룸 102 예약해 줘")
            assert asked.outcome == "NEEDS_CLARIFICATION"
            return await session.answer(asked.run_id, "오후 4시부터 5시까지요")

    result = anyio.run(scenario)
    assert result.outcome == "BOOKED" and result.state["slots"]["start"] == "16:00"


def test_merge_answer_keeps_intents_and_replaces_answered_values() -> None:
    request = parse_request("내일 오후에 2시간 동안 회의실 예약해줘", NOW).to_dict()
    merged = merge_answer(request, parse_request("3시부터 대회의실로", NOW).to_dict())
    assert merged["intents"] == ["book"] and (merged["start"], merged["end"]) == ("15:00", "17:00")
    assert merged["resource_candidates"] == ["R-301"] and merged["date"] == request["date"]
    assert not [f for f in merged["flags"] if f["code"] in ("TIME_MISSING", "TIME_PERIOD_ONLY")]
    assert "user_input" in merged["provenance"]
    still = merge_answer(request, parse_request("잘 모르겠어요", NOW).to_dict())
    assert {f["code"] for f in still["flags"]} >= {"TIME_PERIOD_ONLY", "TIME_MISSING"}
    cancel = merge_answer(parse_request("그 예약 취소해줘", NOW).to_dict(), parse_request("BK-0002", NOW).to_dict())
    assert cancel["booking_ids"] == ["BK-0002"] and not [f for f in cancel["flags"] if f["field"] == "booking_id"]


def test_answering_a_run_that_does_not_wait_for_clarification_is_refused(tmp_path: Path) -> None:
    rt = runtime(tmp_path, approval="interactive")

    async def scenario() -> None:
        async with rt.session() as session:
            paused = await session.start("모레 오후 1시부터 2시까지 스터디룸 102 예약해줘")
            with pytest.raises(RuntimeError):
                await session.answer(paused.run_id, "네")
            with pytest.raises(LookupError):
                await session.resume("RUN-NOPE0000", "AP-1", "approve")
            stopped = await session.resume(paused.run_id, str(paused.approval["approval_id"]), "reject")  # type: ignore[index]
            assert (stopped.status, stopped.outcome) == ("STOPPED", "REFUSED")

    anyio.run(scenario)
