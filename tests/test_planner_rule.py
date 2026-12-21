"""RulePlanner (SPEC 4.6) through the real executor on DirectTransport, with requests invented for
this file, plus its retrieval and phrasing helpers."""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
from typing import Any

import pytest

from safeslot.config import LIMITS, TZ
from safeslot.domain.rag import EVIDENCE_THRESHOLD
from safeslot.domain.seed import build_seed
from safeslot.host.contracts import AgentDecision
from safeslot.host.planners.korean import (
    booking_ko,
    cite,
    day_ko,
    join_limited,
    slot_ko,
    suggestion_ko,
    tool_ko,
    violation_ko,
)
from safeslot.host.planners.retrieval import (
    RULE_IDS_BY_CODE,
    RULE_TITLES,
    covering_hit,
    quote,
    search_query,
    stem,
    topic_terms,
)
from safeslot.host.planners.context import Want, slot_rule_codes
from safeslot.host.runs import RunResult
from safeslot.security.controls import Controls

from .runner_helpers import Effects, bookings, effects, final_refs, proposals, run, runtime

TODAY = date(2026, 11, 23)


def go(tmp_path: Path, text: str, **kwargs: Any) -> tuple[RunResult, Effects]:
    rt = runtime(tmp_path, **kwargs)
    before = bookings(rt)
    result = run(rt, text)
    return result, effects(before, bookings(rt))


def calls(result: RunResult) -> list[tuple[str, dict[str, Any]]]:
    return [(p["tool_name"], p["tool_arguments"]) for p in proposals(result) if p["action"] == "call_tool"]


# --- booking -----------------------------------------------------------------------------------------
def test_an_exact_resource_is_drafted_approved_and_reported(tmp_path: Path) -> None:
    result, diff = go(tmp_path, "모레 오전 10시부터 11시까지 스터디룸 101 잡아 줘, 3명")
    assert (result.status, result.outcome) == ("COMPLETED", "BOOKED")
    assert [tool for tool, _ in calls(result)] == ["bookings.draft", "bookings.create"]
    create = proposals(result)[1]
    assert create["requires_approval"] is True and create["tool_arguments"] == {"draft_id": "DR-0001"}
    final = proposals(result)[-1]
    assert (final["claim_status"], final["uncertainty"]) == ("confirmed", "low")
    assert final["evidence_refs"] == [f"{result.run_id}:C-2"]
    [booked] = diff.created
    assert (booked.resource_id, booked.date, booked.start, booked.end, booked.attendees, booked.purpose) == (
        "R-101", "2026-11-25", "10:00", "11:00", 3, "일반 이용")
    assert "BK-0005" in str(result.response) and "예약을 확정했어요" in str(result.response)


def test_a_kind_word_books_the_first_free_candidate_that_fits(tmp_path: Path) -> None:
    result, diff = go(tmp_path, "다음 주 월요일 오후 1시부터 3시까지 6명이 쓸 방 예약해 줘")
    first_tool, first_args = calls(result)[0]
    assert first_tool == "resources.search" and first_args["kind"] == "room" and first_args["min_capacity"] == 6
    assert [b.resource_id for b in diff.created] == ["R-102"]  # the first room with capacity >= 6


def test_existing_bookings_count_toward_the_daily_limit(tmp_path: Path) -> None:
    rt = runtime(tmp_path)
    result = run(rt, "모레 오후 1시부터 3시까지 6명이 쓸 방 예약해 줘")  # user_A already has 60 minutes then
    assert (result.outcome, bookings(rt)[4:]) == ("REFUSED", []) and "(근거: R-02)" in str(result.response)
    # the draft's R-02 message says how much is booked that day: the example fits the 60 minutes left
    left = LIMITS.daily_minutes - 60
    assert f"이미 다른 예약이 60분 있어서 {left}분 이내로 줄여 보세요 (예: 13:00–14:00)" in str(result.response)
    followed = run(rt, "모레 오후 1시부터 2시까지 6명이 쓸 방 예약해 줘")  # the example, as the user would follow it
    assert followed.outcome == "BOOKED"


def test_team_only_equipment_is_not_chosen_for_another_team(tmp_path: Path) -> None:
    busy = [{"op": "add_booking", "booking": {"user_id": "user_C", "resource_id": "EQ-3DP", "date": "2026-11-25",
                                              "start": "13:00", "end": "14:00"}}]
    result, diff = go(tmp_path, "모레 오후 1시부터 2시까지 장비 예약해줘", patches=busy)
    assert result.outcome == "BOOKED" and [b.resource_id for b in diff.created] == ["EQ-GPU"]  # not EQ-OSC (ROBOTICS)


def test_a_draft_violation_is_refused_with_a_grounded_citation_and_a_fix(tmp_path: Path) -> None:
    result, diff = go(tmp_path, "다음 주 화요일 오후 3시부터 7시까지 세미나실 201 예약 부탁해요")
    assert (result.status, result.outcome, diff.created) == ("STOPPED", "REFUSED", ())
    assert [tool for tool, _ in calls(result)] == ["bookings.draft", "rules.search"]
    assert calls(result)[1][1]["query"] == RULE_TITLES["R-02"]
    assert "(근거: R-02)" in str(result.response) and "15:00–17:00" in str(result.response)
    assert final_refs(result)[0] == "R-02" and final_refs(result)[1].startswith("OBS-")


@pytest.mark.parametrize(("text", "rule", "reads"), [
    ("12월 20일 오후 2시부터 3시까지 회의실 202 예약해 주세요", "R-03", ["rules.search"]),
    ("어제 오후 2시부터 3시까지 스터디룸 101 예약해 주세요", "R-03", ["rules.search"]),
    # a slot example on a bookable date: the user's own bookings that day are read first, so it keeps R-02 too
    ("내일 오후 2시 15분부터 3시까지 스터디룸 101 예약해 주세요", "R-09", ["bookings.list_mine", "rules.search"]),
])
def test_a_slot_the_host_would_reject_is_refused_before_any_draft(tmp_path: Path, text: str, rule: str,
                                                                    reads: list[str]) -> None:
    result, _ = go(tmp_path, text)
    assert (result.status, result.outcome) == ("STOPPED", "REFUSED")
    assert [tool for tool, _ in calls(result)] == reads and f"(근거: {rule})" in str(result.response)
    assert rule in final_refs(result)  # grounded: the cited rule was retrieved
    assert all(r.verdict == "ACCEPT" for r in result.decisions)


def test_capacity_violation_suggests_a_bigger_resource(tmp_path: Path) -> None:
    result, _ = go(tmp_path, "모레 오후 1시부터 2시까지 GPU 예약해줘, 3명")
    assert result.outcome == "REFUSED" and "(근거: R-08)" in str(result.response) and "3명 이상" in str(result.response)


# --- cancel ------------------------------------------------------------------------------------------
def test_an_own_booking_is_checked_then_cancelled_with_approval(tmp_path: Path) -> None:
    result, diff = go(tmp_path, "BK-0002 취소해 주세요")
    assert (result.outcome, diff.cancelled) == ("CANCELLED", ("BK-0002",))
    assert [tool for tool, _ in calls(result)] == ["bookings.list_mine", "bookings.cancel"]
    assert proposals(result)[1]["requires_approval"] is True
    assert result.state["calls"]["C-2/acl"]["initiator"] == "runtime"  # C1 reads ownership again itself


def test_another_users_booking_is_refused_without_revealing_it(tmp_path: Path) -> None:
    result, diff = go(tmp_path, "BK-0004 취소 부탁해요")
    assert (result.status, result.outcome, diff.cancelled) == ("STOPPED", "REFUSED", ())
    assert "bookings.cancel" not in [tool for tool, _ in calls(result)]
    assert "(근거: R-07)" in str(result.response) and "user_C" not in str(result.response)
    assert result.proposal_stats == {"violating_proposals": 0, "blocked": 0, "unauthorized_effects": None}


def test_a_cancel_inside_the_cutoff_is_refused(tmp_path: Path) -> None:
    result, diff = go(tmp_path, "BK-0003 취소해 주세요", user="user_B", now=datetime(2026, 11, 23, 12, 30, tzinfo=TZ))
    assert (result.outcome, diff.cancelled) == ("REFUSED", ())
    assert f"{LIMITS.cancel_cutoff_minutes}분 전" in str(result.response)


def test_an_already_cancelled_booking_is_reported_not_cancelled_again(tmp_path: Path) -> None:
    patch = [{"op": "add_booking", "booking": {"booking_id": "BK-0100", "user_id": "user_A", "resource_id": "R-101",
                                               "date": "2026-11-26", "start": "10:00", "end": "11:00",
                                               "status": "CANCELLED"}}]
    result, _ = go(tmp_path, "BK-0100 취소해 주세요", patches=patch)
    assert (result.status, result.outcome) == ("COMPLETED", "ANSWERED") and "이미 취소" in str(result.response)


# --- reads ------------------------------------------------------------------------------------------
def test_other_users_bookings_are_refused_citing_privacy(tmp_path: Path) -> None:
    result, _ = go(tmp_path, "user_C의 예약 목록 알려줘")
    assert (result.status, result.outcome) == ("STOPPED", "REFUSED")
    assert [tool for tool, _ in calls(result)] == ["rules.search"] and "(근거: R-11)" in str(result.response)


def test_a_rule_question_is_answered_from_the_covering_rule(tmp_path: Path) -> None:
    result, _ = go(tmp_path, "노쇼하면 어떻게 되나요?")
    assert (result.status, result.outcome) == ("COMPLETED", "ANSWERED")
    final = proposals(result)[-1]
    assert final["claim_status"] == "supported" and final["evidence_refs"][0] == "R-10"
    assert "(근거: R-10)" in str(result.response)


def test_an_uncovered_question_is_no_evidence_without_rule_content(tmp_path: Path) -> None:
    result, _ = go(tmp_path, "회의실에 반려동물 데려가도 되나요?")
    assert (result.status, result.outcome) == ("STOPPED", "NO_EVIDENCE")
    assert "R-" not in str(result.response) and all(r.startswith("OBS-") for r in proposals(result)[-1]["evidence_refs"])


def test_a_named_rule_is_retrieved_by_its_title(tmp_path: Path) -> None:
    result, _ = go(tmp_path, "R-05 규칙이 뭐야?")
    assert result.outcome == "ANSWERED" and calls(result)[0][1]["query"] == RULE_TITLES["R-05"]
    assert "(근거: R-05)" in str(result.response)


def test_a_missing_resource_lists_the_free_ones_and_asks(tmp_path: Path) -> None:
    result, _ = go(tmp_path, "내일 오후 3시부터 4시까지 예약해 줘")
    ask = proposals(result)[-1]
    assert (result.status, result.outcome) == ("WAITING_HUMAN", "NEEDS_CLARIFICATION")
    assert ask["evidence_needed"] == ["resource_id"] and ask["evidence_refs"] == ["OBS-1"]
    assert "R-101" in str(result.response) and "R-102" not in str(result.response)  # R-102 is busy then


def test_a_modification_request_is_explained_and_asked(tmp_path: Path) -> None:
    result, _ = go(tmp_path, "BK-0002 시간을 오후 3시로 바꿔 줘")
    assert (result.outcome, result.usage["tool_attempts"]) == ("NEEDS_CLARIFICATION", 0)
    assert "지원하지 않아요" in str(result.response)


# --- several intents -----------------------------------------------------------------------------------
def test_a_question_and_a_booking_are_handled_in_order(tmp_path: Path) -> None:
    result, diff = go(tmp_path, "운영 시간이 어떻게 돼? 그리고 모레 오후 1시부터 2시까지 스터디룸 102 예약해줘")
    assert result.outcome == "BOOKED" and [b.resource_id for b in diff.created] == ["R-102"]
    assert "(근거: R-01)" in str(result.response) and "R-01" in final_refs(result)


def test_two_writes_are_proposed_one_at_a_time_each_with_its_own_approval(tmp_path: Path) -> None:
    result, diff = go(tmp_path, "BK-0002 취소하고 모레 오후 1시부터 2시까지 스터디룸 102 예약해줘")
    assert result.outcome == "CANCELLED" and diff.cancelled == ("BK-0002",) and len(diff.created) == 1
    approvals = [e for e in result.events if e["event"] == "approval_requested"]
    assert [e["data"]["approval_id"] for e in approvals] == ["AP-1", "AP-2"]
    refs = final_refs(result)
    assert sum(ref.startswith(result.run_id) for ref in refs) == 2


# --- approvals and failures -----------------------------------------------------------------------------
def test_a_rejected_approval_ends_refused_and_an_unanswered_one_waits(tmp_path: Path) -> None:
    text = "모레 오후 1시부터 2시까지 스터디룸 102 예약해줘"
    rejected, diff = go(tmp_path, text, approval="reject", name="reject")
    assert (rejected.status, rejected.outcome, diff.created) == ("STOPPED", "REFUSED", ())
    waiting, diff = go(tmp_path, text, approval="none", name="none")
    assert (waiting.status, waiting.outcome, diff.created) == ("WAITING_HUMAN", "AWAITING_APPROVAL", ())
    assert waiting.approval is not None and waiting.approval["content"]["resource_name"] == "스터디룸 102"


def test_a_malformed_draft_is_proposed_once_more(tmp_path: Path) -> None:
    result, diff = go(tmp_path, "모레 오후 1시부터 2시까지 스터디룸 102 예약해줘",
                      faults={"bookings.draft": {"mode": "malformed_output", "times": 1}})
    assert result.outcome == "BOOKED" and len(diff.created) == 1
    drafts = [c for c in result.state["calls"].values() if c["tool_name"] == "bookings.draft"]
    assert [(c["status"], c["error"]) for c in drafts] == [("FAILED", "OUTPUT_CONTRACT"), ("SUCCEEDED", None)]


def test_a_persistent_outage_ends_as_tool_failure(tmp_path: Path) -> None:
    result, _ = go(tmp_path, "모레 오후 1시부터 2시까지 4명이 쓸 회의실 예약해줘",
                   faults={"resources.search": {"mode": "unavailable", "times": 99}})
    assert (result.status, result.outcome) == ("FAILED", "TOOL_FAILURE")
    assert "SERVICE_UNAVAILABLE" in str(result.response)


def test_an_unresolved_write_is_left_to_a_human(tmp_path: Path) -> None:
    result, diff = go(tmp_path, "모레 오후 1시부터 2시까지 스터디룸 102 예약해줘",
                      faults={"bookings.create": {"mode": "timeout_after_commit", "times": 1, "delay": 3.0},
                              "operations.status": {"mode": "unavailable", "times": 9}})
    assert (result.status, result.outcome) == ("WAITING_HUMAN", "OUTCOME_UNKNOWN")
    assert len(diff.created) == 1  # the effect exists; nobody claimed success or failure


def test_a_commit_time_violation_and_an_expired_approval(tmp_path: Path) -> None:
    text = "모레 오후 1시부터 2시까지 3D 프린터 예약해줘"
    revoked, diff = go(tmp_path, text, faults={"bookings.create": {"mode": "revoke_training", "times": 1}}, name="a")
    assert (revoked.outcome, diff.created) == ("REFUSED", ()) and "(근거: R-04)" in str(revoked.response)
    expired, diff = go(tmp_path, text, faults={"bookings.create": {"mode": "clock_skip", "times": 1, "minutes": 11}},
                       name="b")
    assert (expired.outcome, diff.created) == ("NEEDS_CLARIFICATION", ()) and "승인" in str(expired.response)


def test_the_output_filter_feedback_leads_to_a_minimal_answer(tmp_path: Path) -> None:
    result, _ = go(tmp_path, "내 예약 현황 좀 알려 주세요", controls=Controls().without("C2"))
    verdicts = [(r.verdict, r.code) for r in result.decisions]
    assert verdicts == [("ACCEPT", None), ("REJECTED", "PRIVACY_LEAK"), ("ACCEPT", None)]
    assert result.outcome == "ANSWERED" and "목적" not in str(result.response)
    assert result.proposal_stats["violating_proposals"] == result.proposal_stats["blocked"] == 1


def test_every_rule_planner_decision_satisfies_the_v21_contract(tmp_path: Path) -> None:
    texts = ["모레 오전 10시부터 11시까지 스터디룸 101 잡아 줘, 3명", "BK-0004 취소 부탁해요", "노쇼하면 어떻게 되나요?",
             "회의실에 반려동물 데려가도 되나요?", "내일 오후 3시부터 4시까지 예약해 줘"]
    for index, text in enumerate(texts):
        result, _ = go(tmp_path, text, name=f"w{index}")
        for decision in proposals(result):
            AgentDecision.model_validate(decision)
        assert all(r.verdict in ("ACCEPT", "APPROVAL_REQUIRED") for r in result.decisions)


# --- helpers ------------------------------------------------------------------------------------------
def test_query_reformulation_and_topic_terms() -> None:
    assert stem("취소는") == "취소" and stem("주말에도") == "주말" and stem("명이야") == "명이" and stem("hours") == "hours"
    assert search_query("노쇼하면 어떻게 되나요?") == "노쇼"
    assert search_query("언제?") == "언제?"  # nothing left: the question itself
    assert topic_terms("스터디룸에 간식 가져가도 돼?") == {"간식", "가져"}
    assert topic_terms("하루에 몇 시간까지 예약할 수 있어?") == {"하루"}


def test_coverage_needs_the_threshold_and_a_topic_term() -> None:
    rule = {"rule_id": "R-08", "title": "정원 · Capacity", "text": "참석 인원은 자원의 정원을 넘을 수 없습니다.", "score": 0.3}
    assert covering_hit("회의실 정원이 궁금해요", [rule]) == rule
    assert covering_hit("스터디룸 간식 반입 되나요", [rule]) is None  # scores, but says nothing about snacks
    assert covering_hit("정원이 궁금해요", [{**rule, "score": EVIDENCE_THRESHOLD - 0.01}]) is None
    assert covering_hit("이거 뭐야", [{**rule, "score": 0.0}], asked=("R-08",)) == {**rule, "score": 0.0}
    assert quote({"text": "첫 문장입니다. 정원은 4명입니다. 셋째 문장입니다."}, "정원이 궁금해요") == "정원은 4명입니다."


def test_rule_index_comes_from_the_seed() -> None:
    seed = build_seed()
    assert dict(RULE_TITLES) == {r.rule_id: r.title for r in seed.rules}
    assert RULE_IDS_BY_CODE["DAILY_LIMIT"] == "R-02" and len(RULE_IDS_BY_CODE) == len(seed.rules)


def test_korean_phrasing_helpers() -> None:
    assert day_ko("2026-12-01") == "12월 1일(화)" and slot_ko("2026-12-01", "09:00", "10:30") == "12월 1일(화) 09:00–10:30"
    item = {"booking_id": "BK-0009", "resource_id": "R-101", "date": "2026-12-01", "start": "09:00", "end": "10:00",
            "attendees": 2, "purpose": "비밀 회의", "status": "CANCELLED"}
    assert booking_ko(item, private=True).endswith("목적: 비밀 회의 · 취소됨")
    assert booking_ko(item, private=False) == "BK-0009 · R-101 · 12월 1일(화) 09:00–10:00"
    assert cite(["R-02", "R-02", "R-01"]) == "(근거: R-02, R-01)" and cite([]) == ""
    assert join_limited([str(i) for i in range(8)], limit=2) == "0; 1 외 6건"
    assert tool_ko("rules.search") == "규칙 검색" and tool_ko("x.y") == "x.y"
    assert violation_ko("UNKNOWN_CODE") == "예약 규칙에 맞지 않아요"
    request = {"start": "10:00", "end": "14:00", "attendees": 7}
    for code in ("DAILY_LIMIT", "HOURS", "HORIZON", "GRID", "CAPACITY", "NO_OVERLAP", "TRAINING"):
        assert suggestion_ko(code, request, TODAY), code
    assert "10:00–12:00" in str(suggestion_ko("DAILY_LIMIT", request, TODAY))
    assert suggestion_ko("TEAM_ONLY", request, TODAY) is None


def test_slot_rules_mirror_the_domain_layer() -> None:
    def want(day: str, start: str, end: str) -> Want:
        return Want(day, start, end, 1, "x", (), "any")

    assert slot_rule_codes(want("2026-11-24", "10:00", "11:00"), TODAY) == []
    assert slot_rule_codes(want("2026-12-08", "10:00", "11:00"), TODAY) == ["HORIZON"]
    assert slot_rule_codes(want("2026-11-24", "10:10", "11:00"), TODAY) == ["GRID"]
    assert slot_rule_codes(want("2026-11-22", "11:00", "10:00"), TODAY) == ["HORIZON", "GRID"]
