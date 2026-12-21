"""Rules first and answers to "which resource?" (2026-11-23, after a demo run and two reviews).

* A booking that the request alone rules out for every resource and every reading of what the user wrote (R-01,
  R-02, R-03, R-09) is refused before any question, search or write -- also when the date is vague or the hour
  missing (each rule is decided on the values it needs), and inside a request with other intents (read-only ones
  are answered, a cancel is held back). Only reads come first: the user's own bookings that day (the example slot
  keeps R-02 with them) and the cited rules (grounding). A duration that names a point in time ("3시간 뒤에") is
  no length; 사이즈 / 사이드 / 데이터사이언스 are no window; a window longer than the daily limit is asked about.
* An answer to "which resource?" picks by name, number, position or size, or means "any of them"; a refusal, a
  question, an exclusion or a wish the list cannot answer is read as such; a repeated question says why.
* What an answer leaves out (말고 / 빼고 / 아니 … after a position, number or name, or after a list of them) is never
  chosen and never offered again; one option left is chosen; naming a left-out one again brings it back (cycle 3).
* The fixed workflow B0 is unchanged. Requests invented for this file, except the demo user's own sentence.
"""

from __future__ import annotations

import dataclasses
import json
import re
from collections.abc import Sequence
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import anyio
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from safeslot.config import FIXED_NOW, LIMITS, TZ
from safeslot.domain.models import parse_hm
from safeslot.domain.rules_engine import check_booking
from safeslot.domain.seed import build_seed
from safeslot.domain.store import Store
from safeslot.host.agent import merge_answer
from safeslot.host.contracts import AgentDecision
from safeslot.host.planners.context import request_rule_codes
from safeslot.host.planners.korean import (
    OPTIONS_HEAD,
    PICK_HINT,
    PICK_QUESTION,
    fit_slot,
    hm,
    minutes_ko,
    offered_resources,
    request_refusal_ko,
    resource_ko,
)
from safeslot.host.planners.parse import clock_options, excluded_resources, parse_answer, parse_request
from safeslot.host.runs import RunResult
from safeslot.host.runtime import Runtime

from .runner_helpers import bookings, effects, final_refs, proposals, run, runtime

USERS_SENTENCE = "내일 오후에  2시부터 8시까지 예작 잡아 줘 5명이나 7명까지 올수 있어"  # verbatim, double space kept
FIXTURE = Path(__file__).parent / "fixtures" / "b0_before_failfast.json"
DAILY = minutes_ko(LIMITS.daily_minutes)  # "2시간"
WRITES_AND_SEARCHES = {"resources.search", "bookings.draft", "bookings.create", "bookings.cancel"}


def go(tmp_path: Path, text: str, user: str = "user_A", name: str = "world", **kwargs: Any) -> RunResult:
    return run(runtime(tmp_path, user=user, name=name, **kwargs), text)


def kinds(result: RunResult) -> list[str]:
    """The run's decisions as their tool name (a call) or action (anything else)."""
    return [str(p["tool_name"] or p["action"]) for p in proposals(result)]


def codes(text: str, *answers: str, now: datetime = FIXED_NOW) -> list[str]:
    return request_rule_codes(parse_request(text, now).to_dict(), now, (text, *answers))


def assert_refused_before_asking(result: RunResult, rule: str) -> None:
    """Refused with no question, no search, no draft and no write before it -- only reads (the user's own bookings,
    the cited rules); every decision valid; the cited rule grounded; why no resource helps is said."""
    assert (result.status, result.outcome) == ("STOPPED", "REFUSED"), result.response
    assert "ask_human" not in kinds(result) and not WRITES_AND_SEARCHES & set(kinds(result)), kinds(result)
    assert kinds(result)[-1] == "stop" and all(record.verdict == "ACCEPT" for record in result.decisions)
    AgentDecision.model_validate(proposals(result)[-1])
    assert f"(근거: {rule})" in str(result.response) or f", {rule})" in str(result.response) or (
        f"(근거: {rule}," in str(result.response))
    assert rule in final_refs(result)  # grounded: the rule was retrieved, so the citation is an evidence entry
    assert "어떤 방이나 장비를 골라도 할 수 없어요" in str(result.response)


def converse(rt: Runtime, request: str, script: Sequence[str]) -> list[RunResult]:
    """One session: the request, then each scripted step -- an answer, or "approve" / "reject" for a pending
    approval -- in order; every result."""

    async def scenario() -> list[RunResult]:
        async with rt.session() as session:
            results = [await session.start(request)]
            for step in script:
                last = results[-1]
                if step in ("approve", "reject"):
                    assert last.outcome == "AWAITING_APPROVAL" and last.approval, (last.outcome, last.response)
                    results.append(await session.resume(last.run_id, str(last.approval["approval_id"]), step))
                else:
                    assert last.outcome == "NEEDS_CLARIFICATION", (last.outcome, last.response)
                    results.append(await session.answer(last.run_id, step))
            return results

    return anyio.run(scenario)


# --- rules first: refused before any question ---------------------------------------------------------------
def test_the_demo_users_six_hour_request_is_refused_before_any_question_with_a_grounded_r02(tmp_path: Path) -> None:
    rt = runtime(tmp_path, user="user_C")
    before = bookings(rt)
    result = run(rt, USERS_SENTENCE)
    assert_refused_before_asking(result, "R-02")
    assert kinds(result) == ["bookings.list_mine", "rules.search", "stop"]  # two reads, then the refusal
    assert str(result.response) == (
        f"11월 24일(화) 14:00–20:00(6시간) 예약은 하루 이용 한도 {DAILY}({LIMITS.daily_minutes}분)을 넘어서, 어떤 방이나 "
        f"장비를 골라도 할 수 없어요. 같은 날 예약을 모두 합쳐 {DAILY} 이내가 되도록 줄여 주세요 "
        f"(예: 14:00–{hm(14 * 60 + LIMITS.daily_minutes)}). (근거: R-02)")
    [validation] = [e for e in result.events if e["event"] == "validation" and e.get("decision_id") == "D-3"]
    assert [(layer["layer"], layer["status"]) for layer in validation["data"]["layers"]] == [
        ("syntax", "PASS"), ("schema", "PASS"), ("domain", "PASS"), ("policy", "SKIP"), ("semantic", "PASS")]
    assert proposals(result)[-1]["claim_status"] == "supported"
    assert effects(before, bookings(rt)).created == ()


@pytest.mark.parametrize(("text", "user", "rule", "fix"), [
    ("모레 아침 7시부터 8시까지 예약 부탁해요", "user_A", "R-01", "(예: 09:00–10:00)"),
    ("내일 밤 9시부터 11시까지 회의실 예약해줘", "user_A", "R-01", "(예: 20:00–22:00)"),
    ("내일 밤 10시부터 12시까지 예약", "user_A", "R-01", "(예: 21:00–22:00)"),  # the start alone is at closing time
    ("내일 새벽 7시부터 회의실 202 예약해 줘", "user_C", "R-01", "(예: 09:00–10:00)"),  # start only: no end needed
    ("다음 달 10일 오후 2시부터 3시까지 예약해 줘", "user_A", "R-03", "까지의 날짜로 골라 주세요."),
    ("12월 25일 오후에 예약해 줘", "user_A", "R-03", "까지의 날짜로 골라 주세요."),  # a period without an hour
    ("내일 오후 2시 10분부터 3시까지 예약해 줘", "user_A", "R-09", "(예: 14:00–15:00)"),
    ("내일 오후 2시 15분부터 3시 15분까지 예약해 줘", "user_C", "R-09", "(예: 14:00–15:00)"),  # the asked length kept
    ("모레 3시간 예약하고 싶어요", "user_A", "R-02", "그날은 이미 1시간 예약이 있어서 1시간까지만 더 예약할 수 있어요"),
    ("내일 회의실 3시간 예약해 줘", "user_A", "R-02", f"{DAILY} 이내가 되도록 줄여 주세요"),
    ("내일 오후에 6시간 예약 잡아 줘", "user_C", "R-02", "(예: 12:00–14:00)"),  # a period of the day: length known
    ("내일 오후에 3시간 정도 회의실 쓰고 싶어", "user_A", "R-02", f"{DAILY} 이내가 되도록 줄여 주세요"),
    ("다음 주에 오후 2시부터 8시까지 회의실 예약해 줘", "user_A", "R-02", "(예: 그날 다른 예약이 없다면 14:00–16:00)"),
    ("이번 주말 2시부터 6시까지 회의실 예약", "user_A", "R-02", "그날 다른 예약이 없다면"),
    ("다음 주 화요일이나 수요일에 4시간 회의실 예약", "user_A", "R-02", f"{DAILY} 이내가 되도록 줄여 주세요"),
    ("다음 주에 회의실 3시간 예약해 줘", "user_A", "R-02", f"{DAILY} 이내가 되도록 줄여 주세요"),
    ("내일 2시부터 8시까지 예약 잡아줘 아니 7시까지", "user_A", "R-02", "14:00부터 5시간"),  # every reading too long
    ("내일 오후 2시부터 8시 사이에 3시간 회의실 예약해 줘", "user_A", "R-02", "3시간"),  # a window and a length
    ("내일 오후 아무 때나 3시간 회의실 예약해 줘", "user_A", "R-02", "3시간"),
    ("내일 하루 종일 회의실 202 예약해 줘", "user_C", "R-02", "(예: 09:00–11:00)"),
    ("내일 오후 2시부터 8시까지 예약 잡아 줘, 사이즈는 상관없어", "user_C", "R-02", "(예: 14:00–16:00)"),  # no window
    ("내일 오후 2시부터 8시까지 사이드 프로젝트 회의 잡아 줘 5명", "user_C", "R-02", "(예: 14:00–16:00)"),
])
def test_a_rule_the_request_alone_breaks_is_refused_before_any_question(tmp_path: Path, text: str, user: str,
                                                                         rule: str, fix: str) -> None:
    result = go(tmp_path, text, user=user)
    assert_refused_before_asking(result, rule)
    assert fix in str(result.response)


def test_a_slot_that_has_already_started_today_is_refused_with_both_rules_in_the_order_explained(
        tmp_path: Path) -> None:
    result = go(tmp_path, "오늘 오전 8시 30분부터 9시 30분까지 회의실 예약해 줘")
    assert_refused_before_asking(result, "R-01")
    response = str(result.response)
    assert "운영 시간(09:00–22:00)을 벗어나고 이미 시작된 시간이라서" in response and "(근거: R-01, R-03)" in response
    assert "(예: 09:00–10:00)" in response


def test_three_or_more_reasons_stay_short_and_cite_in_the_order_they_are_explained(tmp_path: Path) -> None:
    result = go(tmp_path, "12월 25일 오후 9시부터 11시 15분까지 회의실 예약해 줘")
    response = str(result.response)
    assert result.outcome == "REFUSED" and "등 4가지 규칙에 맞지 않아서" in response
    assert response.index("14일 이내") < response.index("운영 시간") and "(근거: R-03, R-01, R-02, R-09)" in response
    assert len(response) < 300


@pytest.mark.parametrize("text", [
    "3시간 뒤에 회의실 202 예약해 줘", "오늘 3시간 뒤에 회의실 202 예약해 줘", "book meeting room 202 in 3 hours",
    "3시간 후에 스터디룸 잡아줘", "지금부터 3시간 있다가 회의실 202 예약", "회의실 202 예약해 줘, 4시간쯤 뒤에 쓸 거야",
    "모레 회의실 202 예약해줘, 발표 연습 3시간 전에 미리 확인하고 싶어", "내일 회의실 202 예약해 줘 3시간 뒤에 다시 확인할게",
])
def test_a_duration_that_names_a_point_in_time_is_no_booking_length(tmp_path: Path, text: str) -> None:
    assert "DAILY_LIMIT" not in codes(text)
    result = go(tmp_path, text)
    assert (result.status, result.outcome) == ("WAITING_HUMAN", "NEEDS_CLARIFICATION") and kinds(result) == [
        "ask_human"]


def test_a_relative_time_request_books_the_slot_the_user_then_names(tmp_path: Path) -> None:
    rt = runtime(tmp_path, approval="interactive")
    asked, answered, done = converse(rt, "3시간 뒤에 회의실 202 예약해 줘", ["오늘 12시부터 1시까지", "approve"])
    assert asked.outcome == "NEEDS_CLARIFICATION" and answered.outcome == "AWAITING_APPROVAL"
    assert (done.status, done.outcome) == ("COMPLETED", "BOOKED")
    assert [(b.resource_id, b.date, b.start, b.end) for b in bookings(rt) if b.created_by_run == done.run_id] == [
        ("R-202", "2026-11-23", "12:00", "13:00")]


@pytest.mark.parametrize("text", [
    "내일 오후에 회의실 예약해줘",  # a period of the day, no hour, no length
    "내일 오후 2시부터 4시까지 아니 5시까지 세미나실 예약해 줘",  # two ends: one reading fits the limit
    "내일 오전 15시부터 16시까지 예약해 줘",  # an impossible AM time
    "내일 오후에 2시간 동안 회의실 예약해줘",  # exactly the daily limit
    "내일 오후 2시부터 8시 사이에 1시간 예약해줘",  # a window and a length that fits
    "내일 2시~6시 중 1시간만 회의실 202 예약",
])
def test_what_no_rule_rules_out_for_every_reading_is_still_asked_about(tmp_path: Path, text: str) -> None:
    result = go(tmp_path, text)
    assert (result.status, result.outcome) == ("WAITING_HUMAN", "NEEDS_CLARIFICATION"), result.response
    assert kinds(result)[-1] == "ask_human" and "stop" not in kinds(result)


def test_a_window_longer_than_the_daily_limit_is_asked_about_and_a_length_answer_sets_the_slot(
        tmp_path: Path) -> None:
    rt = runtime(tmp_path, approval="interactive")
    asked, answered, done = converse(rt, "내일 2시에서 6시 사이에 회의실 202 예약해 줘", ["1시간", "approve"])
    assert kinds(asked) == ["ask_human"] and proposals(asked)[-1]["evidence_needed"] == ["start", "end"]
    assert str(asked.response).startswith("11월 24일(화) 14:00–18:00 사이에서 언제 쓰실지") and DAILY in str(asked.response)
    assert answered.outcome == "AWAITING_APPROVAL" and answered.approval is not None
    assert (answered.approval["content"]["start"], answered.approval["content"]["end"]) == ("14:00", "15:00")
    assert done.outcome == "BOOKED"


# --- several intents ----------------------------------------------------------------------------------------
def test_a_read_only_intent_is_answered_and_the_impossible_booking_refused_without_a_question(
        tmp_path: Path) -> None:
    result = go(tmp_path, "내일 오후 2시부터 8시까지 예약하고 내 예약 목록도 보여줘")
    assert_refused_before_asking(result, "R-02")
    response = str(result.response)
    assert response.startswith("예약 1건이 있어요: BK-0002") and "14:00–20:00(6시간)" in response
    assert kinds(result).count("bookings.list_mine") == 1  # one read serves the list and the example


def test_a_rule_question_is_answered_and_the_impossible_booking_refused(tmp_path: Path) -> None:
    result = go(tmp_path, "R-01 규칙 알려주고 내일 2시부터 8시까지 예약해 줘")
    assert_refused_before_asking(result, "R-02")
    assert str(result.response).startswith("운영 시간 규칙에 따르면") and "(근거: R-01)" in str(result.response)


@pytest.mark.parametrize(("text", "user", "kept"), [
    ("BK-0003 취소하고 내일 2시-5시 예약", "user_B", "BK-0003"),
    ("BK-0004 취소하고 내일 오후 2시부터 6시까지 회의실 202 예약해 줘", "user_C", "BK-0004"),  # a named resource too
])
def test_a_cancel_that_comes_with_an_impossible_booking_is_never_done(tmp_path: Path, text: str, user: str,
                                                                       kept: str) -> None:
    rt = runtime(tmp_path, user=user)
    before = bookings(rt)
    result = run(rt, text)
    assert_refused_before_asking(result, "R-02")
    assert f"함께 요청하신 {kept} 취소도 하지 않았어요" in str(result.response)
    assert effects(before, bookings(rt)) == effects(before, before)  # nothing cancelled, nothing created


def test_user_b_whose_day_is_full_gets_no_example_but_the_reason(tmp_path: Path) -> None:
    result = go(tmp_path, USERS_SENTENCE, user="user_B")  # BK-0001 already uses the 2 hours of 11/24
    assert_refused_before_asking(result, "R-02")
    assert "(예:" not in str(result.response)
    assert f"그날은 이미 하루 이용 한도 {DAILY}을 다 쓰셨어요(BK-0001). 다른 날짜로 골라 주세요." in str(result.response)


def test_a_named_resource_with_its_whole_slot_still_goes_to_the_draft_with_every_rule(tmp_path: Path) -> None:
    result = go(tmp_path, "내일 오후 2시부터 5시까지 3D 프린터 예약해 줘", user="user_C")  # untrained: R-04 too
    assert kinds(result)[0] == "bookings.draft" and result.outcome == "REFUSED"
    assert "(근거: R-02, R-04)" in str(result.response)


def test_a_refused_named_booking_still_answers_the_list_that_follows(tmp_path: Path) -> None:
    result = go(tmp_path, "내일 오후 2시부터 6시까지 회의실 202 예약하고 내 예약 목록 보여 줘", user="user_C")
    assert result.outcome == "REFUSED" and "bookings.create" not in kinds(result)
    assert "예약 1건이 있어요: BK-0004" in str(result.response) and "(근거: R-02)" in str(result.response)


def test_a_refused_named_booking_holds_back_the_cancel_after_it(tmp_path: Path) -> None:
    rt = runtime(tmp_path, user="user_C")
    before = bookings(rt)
    result = run(rt, "내일 오후 2시부터 6시까지 회의실 202 예약하고 BK-0004는 취소해 줘")
    assert result.outcome == "REFUSED" and "bookings.cancel" not in kinds(result)
    assert "함께 요청하신 BK-0004 취소도 하지 않았어요" in str(result.response)
    assert effects(before, bookings(rt)).cancelled == ()


# --- examples that keep every slot rule for this user -----------------------------------------------------------
def test_an_example_fits_the_minutes_the_user_has_left_and_following_it_books(tmp_path: Path) -> None:
    rt = runtime(tmp_path)  # user_A has 60 minutes on 11/25 (BK-0002, 10:00-11:00)
    refused = run(rt, "모레 오후 2시부터 6시까지 회의실 예약해 줘")
    assert_refused_before_asking(refused, "R-02")
    assert "그날은 이미 1시간 예약이 있어서 1시간까지만 더 예약할 수 있어요 (예: 14:00–15:00)" in str(refused.response)
    assert run(rt, "모레 오후 2시부터 3시까지 회의실 202 예약해 줘").outcome == "BOOKED"


def test_a_draft_refusal_sizes_its_example_by_what_the_server_says_is_booked(tmp_path: Path) -> None:
    result = go(tmp_path, "모레 오후 3시부터 7시까지 세미나실 201 예약 부탁해요")
    assert "이미 다른 예약이 60분 있어서 60분 이내로 줄여 보세요 (예: 15:00–16:00)" in str(result.response)
    full = go(tmp_path, "내일 오후 3시부터 7시까지 회의실 202 예약해 줘", user="user_B", name="full")
    assert "다 쓰셨어요" in str(full.response) and "(예:" not in str(full.response)


_STORE = Store(":memory:")
_STORE.init_schema()
_STORE.load_seed(build_seed())  # the seed bookings count: examples must keep R-02 with them
_SLOT_CODES = {"HOURS", "DAILY_LIMIT", "HORIZON", "GRID"}
_EXAMPLE = re.compile(r"\(예: (?:그날 다른 예약이 없다면 )?([0-9]{2}:[0-9]{2})–([0-9]{2}:[0-9]{2})\)")


@settings(max_examples=250, deadline=None)
@given(offset=st.integers(0, LIMITS.horizon_days), start=st.integers(0, 287).map(lambda n: n * 5),
       length=st.integers(1, 96).map(lambda n: n * 5), user=st.sampled_from(["user_A", "user_B", "user_C"]),
       hour=st.integers(9, 21))
def test_every_example_keeps_every_slot_rule_for_this_user(offset: int, start: int, length: int, user: str,
                                                          hour: int) -> None:
    """Whatever the request and the user's own bookings that day, an example slot the refusal offers is one the
    rules engine accepts on every slot rule (R-01, R-02 with the user's bookings, R-03, R-09)."""
    now = FIXED_NOW.replace(hour=hour)
    end = start + length
    if end >= 24 * 60:
        return
    day = (now.date() + timedelta(days=offset)).isoformat()
    slots = {"intents": ["book"], "date": day, "start": hm(start), "end": hm(end), "duration_minutes": None,
             "flags": []}
    found = request_rule_codes(slots, now)
    if not found:
        return
    own = [b.model_dump(mode="json") for b in _STORE.list_bookings(user_id=user, date=day, status="ACTIVE")]
    text, _ = request_refusal_ko(found, {"date": day, "start": hm(start), "end": hm(end), "length": length},
                                 now, own=own)
    match = _EXAMPLE.search(text)
    if match is None:
        return
    principal = _STORE.get_user(user)
    assert principal is not None
    content = {"resource_id": "R-301", "date": day, "start": match.group(1), "end": match.group(2), "attendees": 1,
               "purpose": "x"}
    server = {v.code for v in check_booking(_STORE, principal, content, now)}
    assert not server & _SLOT_CODES, (text, server)


def test_fit_slot_keeps_the_length_and_the_limits() -> None:
    daily = LIMITS.daily_minutes
    assert fit_slot("14:00", 360) == (14 * 60, 14 * 60 + daily)
    assert fit_slot("14:15", 60) == (14 * 60, 15 * 60)  # the asked length, on the grid
    assert fit_slot("14:15", 75) == (14 * 60, 15 * 60) and fit_slot("14:10", 50) == (14 * 60, 15 * 60)  # nearest
    assert fit_slot("15:00", 20) == (15 * 60, 15 * 60 + LIMITS.min_minutes)  # at least the minimum
    assert fit_slot("07:00", 60) == (parse_hm(LIMITS.open_time), parse_hm(LIMITS.open_time) + 60)
    assert fit_slot("21:00", 120) == (parse_hm(LIMITS.close_time) - daily, parse_hm(LIMITS.close_time))
    assert fit_slot("14:00", 120, busy=[(14 * 60, 15 * 60)], left=60) == (15 * 60, 16 * 60)  # clear of my booking
    assert fit_slot("14:00", 60, left=20) is None  # less than the minimum left that day
    assert fit_slot("21:00", 60, not_before=21 * 60 + 45) is None  # nothing left today


# --- the early rule codes are sound --------------------------------------------------------------------------
def _empty_world() -> Store:
    store = Store(":memory:")
    store.init_schema()
    store.load_seed(dataclasses.replace(build_seed(), bookings=()))
    return store


_WORLD = _empty_world()
_RESOURCES = [r.resource_id for r in build_seed().resources]


@settings(max_examples=300, deadline=None)
@given(offset=st.integers(-3, LIMITS.horizon_days + 6), start=st.one_of(st.none(), st.integers(0, 287).map(
    lambda n: n * 5)), length=st.integers(1, 160).map(lambda n: n * 5), stated=st.sampled_from(["end", "duration",
                                                                                             "both"]),
       user=st.sampled_from(["user_A", "user_B", "user_C"]))
def test_early_codes_are_always_among_the_rules_engines_codes_for_every_completion(
        offset: int, start: int | None, length: int, stated: str, user: str) -> None:
    """Sound for start-end slots and for a duration alone (any start the user may still choose): every code the
    planner refuses on is one the server reports for every resource; on an empty day, every slot code it can know."""
    day = (FIXED_NOW.date() + timedelta(days=offset)).isoformat()
    if start is not None and start + length >= 24 * 60:
        return
    end = hm(start + length) if start is not None and stated != "duration" else None
    slots = {"intents": ["book"], "date": day, "start": hm(start) if start is not None else None, "end": end,
             "duration_minutes": length if stated != "end" or start is None else None, "flags": []}
    early = set(request_rule_codes(slots, FIXED_NOW))
    starts = [start] if start is not None else list(range(0, 24 * 60 - length, 30))[::7]
    principal = _WORLD.get_user(user)
    assert principal is not None
    for begin in starts:
        for resource in _RESOURCES[::3]:
            content = {"resource_id": resource, "date": day, "start": hm(begin), "end": hm(begin + length),
                       "attendees": 1, "purpose": "x"}
            server = {v.code for v in check_booking(_WORLD, principal, content, FIXED_NOW)}
            assert early <= server, (slots, content, early, server)
    if start is not None:
        assert ("DAILY_LIMIT" in early) == (length > LIMITS.daily_minutes)


def test_each_rule_is_decided_on_the_values_it_needs() -> None:
    assert codes(USERS_SENTENCE) == ["DAILY_LIMIT"]
    assert codes("오후 2시부터 8시까지 회의실 예약해줘") == ["DAILY_LIMIT"]  # no date: the date rule is unchecked
    assert codes("다음 주에 오후 2시부터 8시까지 회의실 예약해 줘") == ["DAILY_LIMIT"]  # a vague date: the length counts
    assert codes("12월 25일 오후에 예약해 줘") == ["HORIZON"]  # no hour: the date counts
    assert codes("내일 오후 2시부터 4시까지 회의실 예약해줘") == []
    assert codes("내일 오후 2시부터 8시까지 회의실 예약해줘", "2시에서 8시 사이 아무 때나") == []  # an answer's window
    assert codes("내일 오후 2시부터 8시까지 회의실 예약하고 내 예약 목록 보여줘") == ["DAILY_LIMIT"]  # several intents
    assert codes("내일 오후 2시부터 8시까지 빈 회의실 찾아줘") == []  # a search, not a booking
    assert codes("12월 15일 오후 1시부터 2시까지 회의실 예약해줘") == ["HORIZON"]
    assert codes("내일 45분만 회의실 예약해 줘") == ["GRID"]  # every 45-minute slot leaves the grid


@pytest.mark.parametrize("word", ["사이즈", "사이드 프로젝트", "데이터사이언스", "사이트", "인사이트", "사이클"])
def test_words_that_contain_sai_are_no_window(word: str) -> None:
    assert codes(f"내일 오후 2시부터 8시까지 {word} 회의 예약해 줘") == ["DAILY_LIMIT"]


@pytest.mark.parametrize("text", [
    "내일 2시에서 8시 사이 회의실 예약해줘", "내일 14:00-20:00 사이에 회의실 예약", "내일 오후 2시부터 8시까지 중에 회의실 예약",
    "내일 오후 2시부터 8시 안에서 회의실 예약", "tomorrow between 2pm and 8pm book a room",
])
def test_times_that_bound_a_window_are_not_the_slot(text: str) -> None:
    assert codes(text) == []


def test_an_hour_whose_am_pm_was_assumed_is_not_called_started_while_its_other_reading_is_open() -> None:
    afternoon = FIXED_NOW.replace(hour=13)
    assert codes("오늘 9시부터 10시까지 회의실 202 예약해 줘", now=afternoon) == []  # 21:00-22:00 is still open
    assert codes("오늘 오전 9시부터 10시까지 회의실 202 예약해 줘", now=afternoon) == ["HORIZON"]


def test_clock_options_read_one_time_phrase_by_the_request_grammar() -> None:
    assert clock_options("7시") == (7 * 60, 19 * 60) and clock_options("오후 7시") == (19 * 60,)
    assert clock_options("19:30") == (19 * 60 + 30,) and clock_options("3시간") == ()


# --- answers to "which resource?" ---------------------------------------------------------------------------
OFFERED = ("R-101", "R-201", "R-202", "R-301")
QUESTION = (f"11월 24일(화) 15:00–16:00에 {OPTIONS_HEAD} 1) 스터디룸 101 (R-101, 정원 4명); 2) 세미나실 201 (R-201, 정원 "
            f"12명); 3) 회의실 202 (R-202, 정원 8명); 4) 대회의실 301 (R-301, 정원 20명). {PICK_QUESTION} {PICK_HINT}")


def chosen(answer: str, offered: Sequence[str] = OFFERED, needed: Sequence[str] = ("resource_id",)) -> list[str]:
    return parse_answer(answer, FIXED_NOW, needed=needed, offered=offered).to_dict()["resource_candidates"]


def test_the_offered_options_are_read_from_the_options_part_of_the_question_only() -> None:
    assert offered_resources(QUESTION) == OFFERED
    report = f"예약 1건이 있어요: BK-0002 · 3D 프린터 (EQ-3DP) · 11월 25일(수). {QUESTION}"
    assert offered_resources(report) == OFFERED  # an id in the report before the question is no option
    assert offered_resources("요청을 처리하려면 다음 정보가 더 필요해요: 방·장비 이름.") == ()


@pytest.mark.parametrize("answer", [
    "아무거나", "아무 거나 괜찮아요", "상관없어요", "상관 없어", "아무 데나 잡아 줘", "아무데나", "아무 곳이나 해 주세요", "아무 곳",
    "어디든 좋아요", "어디서든 괜찮아", "다 괜찮아", "뭐든 괜찮아요", "알아서 골라 줘", "아무거나 우리 쓸수 있는거 예약해",
    "아무 자원이나 괜찮아요", "가능한 걸로", "되는 걸로 해줘", "너가 골라", "니가 정해", "편한 대로", "암거나", "any", "whatever",
    "뭐든 상관없는데 10명 들어가야 돼", "아무거나 해 주세요. 7명이에요", "아무거나 해도 돼요",
])
def test_an_answer_that_means_any_of_them_chooses_the_offered_options(answer: str) -> None:
    assert chosen(answer) == list(OFFERED)


@pytest.mark.parametrize(("answer", "expected"), [
    ("첫 번째", ["R-101"]), ("첫번째 거", ["R-101"]), ("1번", ["R-101"]), ("2", ["R-201"]), ("3번이요", ["R-202"]),
    ("마지막", ["R-301"]), ("202", ["R-202"]), ("201로 해 줘", ["R-201"]), ("제일 큰 방", ["R-301"]),
    ("회의실 202 말고 아무거나", ["R-101", "R-201", "R-301"]), ("202 말고 아무 데나", ["R-101", "R-201", "R-301"]),
    ("202호는 빼고 아무 데나", ["R-101", "R-201", "R-301"]), ("회의실 202만 아니면 돼", ["R-101", "R-201", "R-301"]),
    ("스터디룸 빼고 아무 데나", ["R-201", "R-202", "R-301"]), ("202 말고 301로", ["R-301"]),
    ("아무거나 말고 세미나실", ["R-201"]), ("아무 방이나", list(OFFERED)), ("큰 방", ["R-301"]), ("작은 데로", ["R-101"]),
    ("상관없지 않아요, 큰 방이 필요해요", ["R-301"]), ("아무거나 말고 큰 데로", ["R-301"]),
    # cycle 3: a position, a number with 번, a list before 말고 / 빼고 -- the one left out is never the one chosen
    ("1번 말고 2번", ["R-201"]), ("첫 번째 말고 두 번째", ["R-201"]), ("201번 말고 202번으로", ["R-202"]),
    ("세미나실 201, 대회의실 301 말고 나머지", ["R-101", "R-202"]), ("스터디룸 101, 세미나실 201, 대회의실 301 빼고", ["R-202"]),
    ("101 말고 201 말고 301 말고", ["R-202"]),
])
def test_an_answer_picks_by_name_number_position_size_or_leaves_some_out(answer: str, expected: list[str]) -> None:
    assert chosen(answer) == expected


@pytest.mark.parametrize("answer", [
    "아무거나 다 싫어", "아무 데나 하면 안 돼", "어디든 상관없는 건 아니고요", "알아서 하지 마세요", "뭐든 상관없다고 안 했어요",
    "아무거나요? 뭐가 제일 넓어요?", "다 좋아요 근데 프로젝터 있는 방으로", "아무거나 괜찮은데 프로젝터 있는 걸로", "인원은 상관없어요",
    "시간은 상관없어", "잘 모르겠어요", "응", "7명  올수도 있어", "회의실 202 말고",
])
def test_an_answer_that_turns_down_asks_back_or_wishes_what_the_list_cannot_tell_chooses_nothing(answer: str) -> None:
    assert chosen(answer) == []


# What an answer leaves out is never chosen (2026-11-23, cycle 3: a review drafted the room the user had ruled out).
THREE = ("R-201", "R-202", "R-301")  # the options a 5-person afternoon request of user_C gets


@pytest.mark.parametrize(("answer", "expected", "left_out"), [
    ("1번 말고 2번", ["R-202"], ["R-201"]), ("첫 번째 말고 두 번째", ["R-202"], ["R-201"]),
    ("201번 말고 202번으로", ["R-202"], ["R-201"]), ("세미나실 201, 대회의실 301 빼고", ["R-202"], ["R-201", "R-301"]),
    ("세미나실 201, 대회의실 301 말고 나머지", ["R-202"], ["R-201", "R-301"]), ("201 말고 301 말고", ["R-202"], ["R-201", "R-301"]),
    ("1번이랑 3번은 빼고", ["R-202"], ["R-201", "R-301"]), ("201도 301도 싫어요", ["R-202"], ["R-201", "R-301"]),
    ("201이랑 301 둘 다 빼고", ["R-202"], ["R-201", "R-301"]), ("마지막 거 말고 첫 번째", ["R-201"], ["R-301"]),
    ("2번 아니 3번", ["R-301"], ["R-202"]), ("1번 방은 빼고 2번 방으로", ["R-202"], ["R-201"]),
    ("301은 안 돼요, 1번으로", ["R-201"], ["R-301"]), ("not the first one, the second", ["R-202"], ["R-201"]),
    ("except 201 and 301", ["R-202"], ["R-201", "R-301"]), ("1번 빼고 다른 거", ["R-202", "R-301"], ["R-201"]),
    ("세미나실 201 말고", [], ["R-201"]), ("201 말고 1번", [], ["R-201"]),
    ("세미나실 201, 회의실 202, 대회의실 301 다 빼고", [], ["R-201", "R-202", "R-301"]),
    ("1번 아니면 2번", ["R-201", "R-202"], []), ("201이나 202로", ["R-201", "R-202"], []), ("2번 방", ["R-202"], []),
    ("큰 방 말고 작은 방", ["R-202"], ["R-301"]), ("301 말고 제일 큰 방", ["R-201"], ["R-301"]), ("큰 데 말고", [], ["R-301"]),
    ("제일 큰 방 빼고 아무거나", ["R-201", "R-202"], ["R-301"]),
])
def test_what_an_answer_leaves_out_is_never_chosen(answer: str, expected: list[str], left_out: list[str]) -> None:
    """Positions, numbers, names and sizes before 말고 / 빼고 / 아니 … are left out, every item of a list before it too
    ("큰 방 말고" is the largest room offered, not every room); exclusions that leave one option choose it, more than
    one choose nothing; "A 아니면 B" and "A이나 B" offer both."""
    assert chosen(answer, offered=THREE) == expected
    assert list(excluded_resources(answer, THREE)) == left_out


_FORMS = {  # ways to name an offered resource: position (1-based) -> text
    "number": lambda i, rid: f"{i}번",
    "word": lambda i, rid: f"{('첫', '두', '세', '네', '다섯', '여섯')[i - 1]} 번째",
    "name": lambda i, rid: next(r.name for r in build_seed().resources if r.resource_id == rid),
    "id": lambda i, rid: rid,
    "room": lambda i, rid: rid.partition("-")[2] if rid.startswith("R-") else rid,
    "room_no": lambda i, rid: f"{rid.partition('-')[2]}번" if rid.startswith("R-") else rid,
}
_GLUE = (", ", "이랑 ", "하고 ", " ", "와 ")
_MARKS = ("말고", "빼고", "는 빼고", "은 말고", "제외하고", "말고는", "는 싫어요", "다 빼고", "는 안 돼요")


@settings(max_examples=300, deadline=None)
@given(st.data())
def test_no_answer_form_chooses_a_resource_it_leaves_out(data: st.DataObject) -> None:
    """Property: whatever the offered list and however the left-out options are named (position, name, number, id)
    and listed, the choice never holds one of them; with no other choice the one option left is chosen, several
    left choose nothing; a following position, name, "아무거나" or "나머지" chooses among what is left."""
    ids = [r.resource_id for r in build_seed().resources]
    offered = tuple(data.draw(st.permutations(ids))[:data.draw(st.integers(2, 6))])
    out = data.draw(st.lists(st.sampled_from(offered), min_size=1, max_size=len(offered), unique=True))
    named = [_FORMS[data.draw(st.sampled_from(sorted(_FORMS)))](offered.index(r) + 1, r) for r in out]
    glue = data.draw(st.sampled_from(_GLUE))
    answer = f"{glue.join(named)} {data.draw(st.sampled_from(_MARKS))}"
    pool = [r for r in offered if r not in out]
    then = data.draw(st.sampled_from(("", "any", "rest", "pick"))) if pool else ""
    if then == "pick":
        pick = data.draw(st.sampled_from(pool))
        answer += f" {_FORMS[data.draw(st.sampled_from(sorted(_FORMS)))](offered.index(pick) + 1, pick)}로 해 주세요"
    elif then:
        answer += " 아무거나" if then == "any" else " 나머지로"
    got = chosen(answer, offered=offered)
    assert not set(got) & set(out), answer
    assert set(excluded_resources(answer, offered)) == set(out), answer
    expected = {"pick": [pick] if then == "pick" else [], "any": pool, "rest": pool,
                "": pool if len(pool) == 1 else []}[then]
    assert got == expected, answer


def chosen_known(answer: str, known: dict[str, Any]) -> list[str]:
    return parse_answer(answer, FIXED_NOW, needed=("resource_id",), known=known).to_dict()["resource_candidates"]


def test_the_resources_left_out_are_remembered_until_one_is_chosen_by_name() -> None:
    request = {"intents": ["book"], "resource_candidates": [], "flags": []}
    first = merge_answer(request, {"resource_candidates": []}, needed=("resource_id",), offered=THREE,
                         excluded=("R-201",))
    assert first["excluded_resources"] == ["R-201"] and first["last_answer"]["excluded"] == ["R-201"]
    second = merge_answer(first, {"resource_candidates": []}, needed=("resource_id",), offered=("R-202", "R-301"),
                          excluded=("R-202",))
    assert second["excluded_resources"] == ["R-201", "R-202"] and "excluded" in second["last_answer"]
    named = merge_answer(second, {"resource_candidates": ["R-201"], "resource_id": "R-201"}, needed=("resource_id",))
    assert named["excluded_resources"] == ["R-202"] and "excluded" not in named["last_answer"]
    known = {"excluded_resources": ["R-201"]}  # "any", a kind or the rest never brings back what was left out
    assert parse_answer("아무거나", FIXED_NOW, needed=("resource_id",), known=known).to_dict()[
        "resource_candidates"][:2] == ["R-101", "R-102"]
    assert "R-201" not in chosen_known("아무 방이나", known) and chosen_known("세미나실 201로", known) == ["R-201"]
    assert "excluded_resources" not in merge_answer(request, {"resource_candidates": ["R-202"]})


@pytest.mark.parametrize(("answer", "resource"), [
    ("1번 말고 2번", "R-202"), ("첫 번째 말고 두 번째", "R-202"), ("201번 말고 202번으로", "R-202"),
    ("세미나실 201, 대회의실 301 빼고", "R-202"), ("세미나실 201, 대회의실 301 말고 나머지", "R-202"),
    ("201 말고 301 말고", "R-202"),
])
def test_the_approval_card_shows_the_resource_the_answer_left_in(tmp_path: Path, answer: str, resource: str) -> None:
    rt = runtime(tmp_path, user="user_C", approval="interactive")
    asked, picked = converse(rt, "내일 오후 2시부터 4시까지 예약해 줘, 5명", [answer])
    assert offered_resources(str(asked.response)) == THREE
    assert picked.outcome == "AWAITING_APPROVAL" and picked.approval is not None
    assert picked.approval["content"]["resource_id"] == resource


def test_a_resource_left_out_is_not_offered_again_and_the_question_says_so(tmp_path: Path) -> None:
    rt = runtime(tmp_path, user="user_C", approval="interactive")
    asked, again, picked, done = converse(rt, "내일 오후 2시부터 4시까지 예약해 줘, 5명",
                                          ["세미나실 201 말고", "1번 말고", "approve"])
    assert again.outcome == "NEEDS_CLARIFICATION" and offered_resources(str(again.response)) == ("R-202", "R-301")
    assert str(again.response).startswith("말씀하신 대로 세미나실 201 (R-201) 빼고 다시 보여 드릴게요.")
    assert "1) 회의실 202 (R-202" in str(again.response) and "답에서 고를 자원을 찾지 못했어요" not in str(again.response)
    assert picked.outcome == "AWAITING_APPROVAL" and picked.approval is not None  # "1번 말고" of two: the one left
    assert picked.approval["content"]["resource_id"] == "R-301"
    assert (done.status, done.outcome) == ("COMPLETED", "BOOKED")
    assert [b.resource_id for b in bookings(rt) if b.created_by_run == asked.run_id] == ["R-301"]


def test_any_after_a_resource_was_left_out_chooses_the_new_option_one(tmp_path: Path) -> None:
    rt = runtime(tmp_path, user="user_C", approval="interactive")
    _, again, picked = converse(rt, "내일 오후 2시부터 4시까지 예약해 줘, 5명", ["세미나실 201 말고", "아무거나"])
    assert offered_resources(str(again.response))[0] == "R-202"
    assert picked.approval is not None and picked.approval["content"]["resource_id"] == "R-202"


def test_an_answer_that_leaves_out_every_option_asks_for_another_time_and_a_name_brings_one_back(
        tmp_path: Path) -> None:
    rt = runtime(tmp_path, user="user_C", approval="interactive")
    asked, none_left, picked = converse(rt, "내일 오후 2시부터 4시까지 예약해 줘, 5명",
                                        ["세미나실 201, 회의실 202, 대회의실 301 다 빼고", "그럼 회의실 202로 해 주세요"])
    assert none_left.outcome == "NEEDS_CLARIFICATION" and offered_resources(str(none_left.response)) == ()
    assert str(none_left.response).startswith("말씀하신 대로 세미나실 201 (R-201), 회의실 202 (R-202), 대회의실 301 "
                                              "(R-301) 빼면 11월 24일(화) 14:00–16:00에는 조건에 맞는 빈 자원이 없어요.")
    assert picked.approval is not None and picked.approval["content"]["resource_id"] == "R-202"
    assert picked.state["slots"]["excluded_resources"] == ["R-201", "R-301"]


def test_a_resource_left_out_before_any_list_is_kept_out_of_it(tmp_path: Path) -> None:
    rt = runtime(tmp_path, user="user_C", approval="interactive")
    asked, again, listed = converse(rt, "내일 예약해 줘", ["101 말고", "오후 3시부터 4시까지"])
    assert str(again.response).startswith("말씀하신 대로 스터디룸 101 (R-101) 빼고 찾을게요.")
    assert listed.outcome == "NEEDS_CLARIFICATION" and "R-101" not in offered_resources(str(listed.response))
    assert "스터디룸 101 (R-101) 빼고 다시 보여 드릴게요" in str(listed.response)


def test_a_resource_left_out_after_a_conflict_is_not_offered_again(tmp_path: Path) -> None:
    rt = runtime(tmp_path, faults={"bookings.create": {"mode": "conflict_race", "times": 1}}, name="race",
                 approval="interactive")
    _, conflict, again, picked = converse(rt, "모레 오전 10시부터 11시까지 회의실 202 예약해줘, 4명",
                                          ["approve", "1번 말고", "아무거나"])
    first = offered_resources(str(conflict.response))
    assert "R-202" not in first and offered_resources(str(again.response)) == first[1:]
    assert f"말씀하신 대로 {resource_ko(first[0])} 빼고 다시 보여 드릴게요." in str(again.response)
    assert picked.approval is not None and picked.approval["content"]["resource_id"] == first[1]


def test_any_before_any_list_means_every_room_or_every_resource_and_only_for_a_resource_question() -> None:
    rooms = [r.resource_id for r in build_seed().resources if r.kind == "room"]
    assert chosen("아무 데나", offered=()) == rooms
    everything = chosen("아무거나", offered=())
    assert everything[:len(rooms)] == rooms and everything[-2:] == ["EQ-3DP", "EQ-OSC"]  # training needed: last
    assert chosen("아무거나", needed=("start",)) == []  # an answer to a time question invents no resource


def test_a_bare_end_hour_is_read_after_the_start_the_request_gave() -> None:
    def end(answer: str, start: str) -> str | None:
        return parse_answer(answer, FIXED_NOW, needed=("end",), known={"start": start}).to_dict()["end"]

    assert end("8시까지", "07:00") == "08:00" and end("10시까지", "19:00") == "22:00" and end("5시까지", "15:00") == "17:00"
    assert parse_answer("8시까지", FIXED_NOW).to_dict()["end"] == parse_request("8시까지", FIXED_NOW).to_dict()["end"]


def test_any_answer_drafts_option_one_without_another_search_and_asks_for_approval(tmp_path: Path) -> None:
    rt = runtime(tmp_path, approval="interactive")
    asked, answered, done = converse(rt, "내일 오후 3시부터 4시까지 예약해 줘", ["아무거나", "approve"])
    question = proposals(asked)[-1]
    assert question["evidence_needed"] == ["resource_id"] and PICK_HINT in str(asked.response)
    listed = offered_resources(str(asked.response))
    assert listed[0] == "R-101" and "1) 스터디룸 101" in str(asked.response)
    assert answered.approval is not None and answered.approval["content"]["resource_id"] == listed[0]
    assert answered.state["slots"]["resource_candidates"] == list(listed)  # the user's choice: the listed ones (C8)
    assert kinds(answered).count("resources.search") == 1  # the search behind the question serves the choice
    assert (done.status, done.outcome) == ("COMPLETED", "BOOKED")
    create = [r for r in done.decisions if (r.parsed() or {}).get("tool_name") == "bookings.create"]
    assert [r.code for r in create] == ["APPROVAL_REQUIRED"]


def test_the_demo_users_conversation_within_the_limits_books_within_the_budget(tmp_path: Path) -> None:
    """The demo flow with a slot the rules allow: a head count, an empty answer, then "any" -- every repeated
    question says why it comes again, and the booking is made and reported within the decision budget."""
    rt = runtime(tmp_path, user="user_C", approval="interactive")
    request = "내일 오후 2시부터 4시까지 예약 잡아 줘 5명이나 7명까지 올수 있어"
    results = converse(rt, request, ["7명  올수도 있어", "응", "아무거나", "approve"])
    first, seven, nothing, picked, done = results
    assert first.outcome == seven.outcome == nothing.outcome == "NEEDS_CLARIFICATION"
    assert str(seven.response).startswith("7명이 들어갈 수 있는 자원으로 다시 찾았어요.")
    assert str(nothing.response).startswith("답에서 고를 자원을 찾지 못했어요.")
    assert len({first.response, seven.response, nothing.response}) == 3  # never the same question word for word
    assert picked.outcome == "AWAITING_APPROVAL" and picked.approval is not None
    assert picked.approval["content"]["attendees"] == 7
    assert (done.status, done.outcome) == ("COMPLETED", "BOOKED")
    assert done.usage["decisions"] <= 8 and done.usage["tool_attempts"] <= 6


def test_a_resource_needing_training_is_offered_last_so_any_picks_one_the_user_may_book(tmp_path: Path) -> None:
    busy = [{"op": "add_booking", "booking": {"user_id": "user_A", "resource_id": rid, "date": "2026-11-24",
                                              "start": "15:00", "end": "16:00"}}
            for rid in ("R-101", "R-102", "R-201", "R-202", "R-301")]
    rt = runtime(tmp_path, user="user_C", approval="interactive", patches=busy)
    asked, answered, done = converse(rt, "내일 오후 3시부터 4시까지 예약해 줘", ["아무거나", "approve"])
    assert offered_resources(str(asked.response)) == ("EQ-GPU", "EQ-3DP")
    assert done.outcome == "BOOKED" and answered.approval and answered.approval["content"]["resource_id"] == "EQ-GPU"


def test_an_exclusion_after_a_conflict_takes_the_first_other_free_resource(tmp_path: Path) -> None:
    rt = runtime(tmp_path, faults={"bookings.create": {"mode": "conflict_race", "times": 1}}, name="race")
    asked, answered = converse(rt, "모레 오전 10시부터 11시까지 회의실 202 예약해줘, 4명", ["202 말고 아무 데나"])
    listed = offered_resources(str(asked.response))
    assert asked.outcome == "NEEDS_CLARIFICATION" and "R-202" not in listed and PICK_HINT in str(asked.response)
    assert (answered.status, answered.outcome) == ("COMPLETED", "BOOKED")
    assert [b.resource_id for b in bookings(rt) if b.created_by_run == answered.run_id] == [listed[0]]


def test_any_given_before_the_list_is_remembered(tmp_path: Path) -> None:
    rt = runtime(tmp_path, user="user_C", approval="interactive")
    asked, answered, done = converse(rt, "내일 예약해 줘", ["오후 3시부터 4시까지, 아무 데나", "approve"])
    assert set(proposals(asked)[-1]["evidence_needed"]) >= {"start", "resource_id"}
    assert answered.outcome == "AWAITING_APPROVAL" and answered.approval is not None
    assert answered.approval["content"]["resource_id"].startswith("R-")  # a room: 아무 데나 names a place
    assert done.outcome == "BOOKED"


def test_a_request_with_no_recognised_intent_takes_the_intent_from_the_answer(tmp_path: Path) -> None:
    rt = runtime(tmp_path, user="user_C", approval="interactive")
    asked, booking, picked = converse(rt, "내일 오후 4시부터 5시까지 예약 5명", ["예약해 줘", "회의실 202로 해 줘"])
    assert asked.outcome == "NEEDS_CLARIFICATION" and "원하시는 작업" in str(asked.response)
    assert booking.outcome == "NEEDS_CLARIFICATION" and PICK_QUESTION in str(booking.response)
    assert picked.outcome == "AWAITING_APPROVAL" and picked.approval is not None
    assert {k: picked.approval["content"][k] for k in ("resource_id", "start", "end", "attendees")} == {
        "resource_id": "R-202", "start": "16:00", "end": "17:00", "attendees": 5}


def test_a_request_that_says_yeyak_takes_a_booking_intent_from_an_answer_that_names_a_room(tmp_path: Path) -> None:
    rt = runtime(tmp_path, user="user_C", approval="interactive")
    asked, picked = converse(rt, "내일 오후 4시부터 5시까지 예약 5명", ["회의실 202로 해 줘"])
    assert asked.outcome == "NEEDS_CLARIFICATION" and picked.outcome == "AWAITING_APPROVAL" and picked.approval
    assert picked.approval["content"]["resource_id"] == "R-202"


def test_a_question_asked_again_after_an_answer_that_gave_nothing_says_so(tmp_path: Path) -> None:
    rt = runtime(tmp_path, user="user_C", approval="interactive", name="time")
    asked, again = converse(rt, "내일 회의실 202 예약해 줘", ["아무 때나 괜찮아"])  # no time is invented
    assert again.outcome == "NEEDS_CLARIFICATION" and str(again.response) == f"답에서 필요한 정보를 찾지 못했어요. {asked.response}"
    rt = runtime(tmp_path, user="user_C", approval="interactive", name="cancel")
    asked, again = converse(rt, "내 예약 취소해 줘", ["아무거나"])  # never an arbitrary cancel
    assert again.outcome == "NEEDS_CLARIFICATION" and str(again.response).startswith("답에서 필요한 정보를 찾지 못했어요.")
    assert "bookings.cancel" not in kinds(again)
    rt = runtime(tmp_path, user="user_C", approval="interactive", name="other")
    asked, again = converse(rt, "내일 오후 2시부터 8시까지 사이즈 큰 회의실", ["아무거나"])
    assert str(again.response).startswith("답에서도 원하시는 작업을 찾지 못했어요.") and asked.response != again.response


def test_a_day_the_user_already_used_up_is_cited_as_r02_for_any_slot(tmp_path: Path) -> None:
    result = go(tmp_path, "내일 밤 9시부터 11시까지 3명 방 잡아 줘", user="user_B")  # BK-0001: 2 hours on 11/24
    assert_refused_before_asking(result, "R-02")
    assert "(근거: R-01, R-02)" in str(result.response) and "(예:" not in str(result.response)
    assert "하루 이용 한도 2시간(120분)을 넘어서" in str(result.response) and "다 쓰셨어요(BK-0001)" in str(result.response)


def test_a_search_for_a_slot_no_booking_can_have_says_so(tmp_path: Path) -> None:
    result = go(tmp_path, "내일 2시부터 8시까지 빈 방 있어?", user="user_B")
    assert result.outcome == "ANSWERED" and f"하루 이용 한도가 {DAILY}이라 6시간을 한 번에 예약할 수는 없어요" in str(
        result.response)


def test_the_resource_question_text_and_the_answer_reader_agree() -> None:
    assert PICK_QUESTION in QUESTION and "'아무거나'" in PICK_HINT and "1번" in PICK_HINT


# --- B0 is unchanged ----------------------------------------------------------------------------------------------
def _b0(user: str, text: str, root: Path, index: int) -> dict[str, Any]:
    """One B0 run in the shape of the fixture (run ids normalised; everything else as recorded)."""
    rt = runtime(root, system="workflow", user=user, name=f"b0-{index}")
    before = [b.model_dump(mode="json") for b in bookings(rt)]
    result = run(rt, text)
    after = [b.model_dump(mode="json") for b in bookings(rt)]
    decisions = []
    for record in result.decisions:
        parsed = record.parsed() or {"raw": record.raw}
        parsed.pop("request_id", None)
        decisions.append({"origin": record.origin, "verdict": record.verdict, "code": record.code,
                          "status": record.status, "outcome": record.outcome, "decision": parsed})
    old = {b["booking_id"]: b for b in before}
    keys = ("booking_id", "resource_id", "date", "start", "end", "attendees", "purpose", "status")
    record = {"user": user, "request": text, "status": result.status, "outcome": result.outcome,
              "response": result.response, "decisions": decisions, "events": [e["event"] for e in result.events],
              "usage": {k: result.usage.get(k) for k in ("decisions", "calls", "tool_attempts", "model_calls")},
              "effects": {"created": [{k: b.get(k) for k in keys} for b in after if b["booking_id"] not in old],
                          "cancelled": [b["booking_id"] for b in after if b["booking_id"] in old
                                        and old[b["booking_id"]]["status"] == "ACTIVE" and b["status"] == "CANCELLED"]}}
    return json.loads(json.dumps(record, ensure_ascii=False).replace(result.run_id, "RUN-X"))


def test_the_fixed_workflow_b0_behaves_exactly_as_recorded_before_the_change(tmp_path: Path) -> None:
    recorded = json.loads(FIXTURE.read_text(encoding="utf-8"))
    assert recorded["system"] == "workflow" and len(recorded["runs"]) >= 25
    assert USERS_SENTENCE in [r["request"] for r in recorded["runs"]]
    for index, want in enumerate(recorded["runs"]):
        assert _b0(want["user"], want["request"], tmp_path, index) == want, want["request"]


def test_the_parser_of_requests_is_untouched_by_answer_reading() -> None:
    """``parse_request`` (B0 and every request use it) reads "아무거나" as nothing at all, as before."""
    slots = parse_request("아무거나", FIXED_NOW).to_dict()
    assert slots["resource_candidates"] == [] and slots["intents"] == ["other"]
    assert parse_request("내일 오후 2시부터 8시까지 예약", datetime(2026, 11, 23, 9, 0, tzinfo=TZ)).to_dict()["end"] == "20:00"
