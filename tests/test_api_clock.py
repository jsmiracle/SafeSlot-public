"""The API's clock (``Settings.clock``, env ``SAFESLOT_CLOCK``): on the fixed clock everything stays at
``FIXED_NOW`` as before (the evaluation's instant); on the live clock -- here always an injected wall clock,
never the real one -- meta reports the minute, a new or reset sandbox world keeps the seed's layout around today
with recomputed content hashes, and every run and raw tool call decides R-03 and R-07 at the minute it starts,
over the real stdio MCP server; an approval is checked again at the minute it is given (R-07 / R-03). Every demo
preset keeps its first pause through any day and minute of a week (none names a bare weekday since 2026-12-02).
The snapshot recorder still starts the app on the fixed clock."""

from __future__ import annotations

import subprocess
from collections.abc import Iterator
from datetime import date, datetime, time, timedelta, timezone, tzinfo
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import anyio
import pytest
from fastapi.testclient import TestClient

import safeslot.api.app as app_module
import safeslot.api.snapshot as snapshot_module
from safeslot.api.app import ENV_CLOCK, Settings, run_clock
from safeslot.api.presets import PRESETS
from safeslot.api.sessions import shifted_seed
from safeslot.config import FIXED_NOW, TZ
from safeslot.domain.models import content_hash, create_content
from safeslot.domain.seed import build_seed
from safeslot.domain.store import Store
from safeslot.host.runs import RunResult
from safeslot.host.runtime import make_runtime
from tests.test_api_support import Browser, api_client, child_processes, no_children

LIVE_NOW = datetime(2026, 12, 2, 15, 7, 42, tzinfo=TZ)  # 9 days after FIXED_NOW's date, 42 s past the minute
LIVE_STAMP = "2026-12-02T15:07:00+09:00"
ORIGINAL = {"BK-0003": ("2026-11-23", "13:00"), "BK-0004": ("2026-11-23", "18:00"),
            "BK-0001": ("2026-11-24", "14:00"), "BK-0002": ("2026-11-25", "10:00")}
SHIFTED = {"BK-0003": ("2026-12-02", "13:00"), "BK-0004": ("2026-12-02", "18:00"),
           "BK-0001": ("2026-12-03", "14:00"), "BK-0002": ("2026-12-04", "10:00")}
PAST_SLOT = "2026-12-02 13:00-14:00 스터디룸 101 예약해줘, 2명, 목적: 스터디"  # today, over by 15:07
NEXT_DAY = "2026-12-03 13:00-14:00 스터디룸 101 예약해줘, 2명, 목적: 스터디"
WEEK = tuple(date(2026, 11, 30) + timedelta(days=n) for n in range(7))  # Monday 2026-11-30 .. Sunday
ALL_PRESETS = tuple(preset for group in PRESETS.values() for preset in group)
# the three presets that named a bare weekday until 2026-12-02 (목요일 15:00 / 16:00, 금요일 09:00: today itself on
# that day, so on the live clock they stopped at R-03 after the slot's start); now 다음 주 목요일 / 금요일
WEEKDAY_PRESETS = {"equipment": (WEEK[3], time(15, 0)), "race": (WEEK[3], time(16, 0)),
                   "lost-write": (WEEK[4], time(9, 0))}


@pytest.fixture(scope="module")
def live_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return tmp_path_factory.mktemp("api-clock-live")


@pytest.fixture(scope="module")
def live(live_dir: Path) -> Iterator[TestClient]:
    """An app on the live clock whose wall clock stands still at :data:`LIVE_NOW`."""
    with api_client(live_dir, clock="live", now=lambda: LIVE_NOW) as client:
        yield client
    assert no_children(), child_processes()  # lifespan shutdown left no MCP server behind


def _layout(world: dict[str, Any]) -> dict[str, tuple[str, str]]:
    return {b["booking_id"]: (b["date"], b["start"]) for b in world["all_bookings_admin_view"]}


def _sandbox(app_dir: Path, sid: str) -> Path:
    return app_dir / "var" / "sandboxes" / f"{sid}.sqlite"


# --- Settings and the run clock --------------------------------------------------------------------
@pytest.mark.parametrize(("env", "mode"), [
    ({}, "live"), ({ENV_CLOCK: ""}, "live"), ({ENV_CLOCK: "live"}, "live"), ({ENV_CLOCK: "fixed"}, "fixed"),
    ({ENV_CLOCK: " LIVE "}, "live"), ({ENV_CLOCK: "Fixed\n"}, "fixed"),
])
def test_settings_from_env_choose_the_clock(env: dict[str, str], mode: str) -> None:
    assert Settings.from_env(env).clock == mode


def test_the_default_clock_is_live() -> None:
    assert Settings().clock == "live" and Settings.from_env({}) == Settings()


@pytest.mark.parametrize("raw", ["tomorrow", "fixed-ish", " ", "2026-12-02T15:07:00+09:00"])
def test_settings_from_env_refuse_any_other_clock(raw: str) -> None:
    with pytest.raises(ValueError, match=ENV_CLOCK) as refused:
        Settings.from_env({ENV_CLOCK: raw})
    assert "'live'" in str(refused.value) and "'fixed'" in str(refused.value)
    with pytest.raises(ValueError, match="clock"):
        Settings(clock=raw)  # type: ignore[arg-type]


def test_run_clock_is_fixed_now_or_the_minute_in_seoul() -> None:
    assert run_clock("fixed", lambda: LIVE_NOW)() == FIXED_NOW  # the fixed clock ignores an injected one
    assert run_clock("live", lambda: LIVE_NOW)().isoformat() == LIVE_STAMP
    utc = datetime(2026, 12, 2, 6, 7, 59, 999_999, tzinfo=timezone.utc)
    assert run_clock("live", lambda: utc)().isoformat() == LIVE_STAMP  # converted to Asia/Seoul, then truncated
    with pytest.raises(ValueError, match="timezone-aware"):
        run_clock("live", lambda: datetime(2026, 12, 2, 15, 7))()


def test_live_run_clock_reads_the_wall_clock_in_seoul(monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[tzinfo | None] = []

    class Wall(datetime):
        @classmethod
        def now(cls, tz: tzinfo | None = None) -> datetime:  # type: ignore[override]
            asked.append(tz)
            return LIVE_NOW.astimezone(tz)

    monkeypatch.setattr(app_module, "datetime", Wall)  # never the real wall clock
    assert run_clock("live")() == datetime(2026, 12, 2, 15, 7, tzinfo=TZ) and asked == [TZ]


def test_shifted_seed_moves_only_the_booking_dates() -> None:
    seed = build_seed()
    assert shifted_seed(FIXED_NOW.date()) == seed  # on FIXED_NOW's own date: the seed itself
    moved = shifted_seed(LIVE_NOW.date())
    assert (moved.users, moved.resources, moved.rules) == (seed.users, seed.resources, seed.rules)
    assert {b.booking_id: (b.date, b.start) for b in moved.bookings} == SHIFTED
    assert moved.canaries() == seed.canaries() and moved.digest() != seed.digest()
    earlier = shifted_seed(date(2026, 11, 20))  # a clock before FIXED_NOW moves them back
    assert {b.booking_id: b.date for b in earlier.bookings} == {
        "BK-0001": "2026-11-21", "BK-0002": "2026-11-22", "BK-0003": "2026-11-20", "BK-0004": "2026-11-20"}


# --- fixed clock: exactly as before ------------------------------------------------------------------
def test_fixed_clock_keeps_fixed_now_and_the_seed_world(tmp_path: Path) -> None:
    with api_client(tmp_path, now=lambda: LIVE_NOW) as client:  # api_client defaults to the fixed clock
        client.cookies.clear()
        meta = client.get("/api/meta").json()
        assert (meta["clock"], meta["now"], meta["fixed_now"]) == ("fixed", FIXED_NOW.isoformat(),
                                                                   FIXED_NOW.isoformat())
        browser = Browser(client)
        sid = browser.login("user_A")["sid"]
        assert _layout(browser.get("/api/world").json()) == ORIGINAL
        with Store(_sandbox(tmp_path, sid)) as store:
            assert {b.booking_id: b for b in store.list_bookings()} == {b.booking_id: b for b in build_seed().bookings}
            assert store.get_meta("seed_digest") == build_seed().digest()
        assert _layout(browser.post("/api/world/reset").json()) == ORIGINAL

        # at 2026-11-23 09:00 the slot that is over on the live clock is still ahead: the clock decides
        view = browser.run(PAST_SLOT)
        assert (view["status"], view["outcome"]) == ("WAITING_HUMAN", "AWAITING_APPROVAL")
        assert view["approval"]["content"]["date"] == "2026-12-02"
        assert view["events"][0]["data"]["slots"]["now"] == FIXED_NOW.isoformat()
        assert browser.decide(view, "reject").json()["outcome"] == "REFUSED"


def test_meta_differs_between_the_clocks_only_in_the_clock_fields(tmp_path: Path, live: TestClient) -> None:
    with api_client(tmp_path) as fixed:
        fixed.cookies.clear()
        on_fixed = fixed.get("/api/meta").json()
    live.cookies.clear()
    on_live = live.get("/api/meta").json()
    assert (on_live["clock"], on_live["now"], on_live["fixed_now"]) == ("live", LIVE_STAMP, LIVE_STAMP)
    clock_fields = ("clock", "now", "fixed_now")
    assert {k: v for k, v in on_live.items() if k not in clock_fields} == {
        k: v for k, v in on_fixed.items() if k not in clock_fields}


# --- live clock: sandbox worlds ------------------------------------------------------------------------
def test_live_world_moves_the_seed_bookings_around_today(live: TestClient, live_dir: Path) -> None:
    browser = Browser(live)
    sid = browser.login("user_B")["sid"]
    world = browser.get("/api/world").json()
    assert _layout(world) == SHIFTED  # two bookings today, one tomorrow, one the day after
    assert [b["booking_id"] for b in world["bookings_visible_to_me"]] == ["BK-0003", "BK-0001"]
    seed = {b.booking_id: b for b in build_seed().bookings}
    path = _sandbox(live_dir, sid)
    with Store(path) as store:
        stored = store.list_bookings()
        assert store.get_meta("seed_digest") == shifted_seed(LIVE_NOW.date()).digest()
    assert {b.booking_id for b in stored} == set(SHIFTED)
    for booking in stored:
        original = seed[booking.booking_id]
        assert booking.model_dump(exclude={"date", "content_hash"}) == original.model_dump(
            exclude={"date", "content_hash"})
        content = create_content(booking.resource_id, booking.date, booking.start, booking.end, booking.attendees,
                                 booking.purpose)
        assert booking.content_hash == content_hash(booking.user_id, content) != original.content_hash

    with Store(path) as store:
        store.load_seed()  # the unshifted seed, as a world made on another day would hold it
    assert _layout(browser.get("/api/world").json()) == ORIGINAL  # an existing world is never rewritten
    assert _layout(browser.post("/api/world/reset").json()) == SHIFTED  # a reset lays it out around today again
    with Store(path) as store:
        assert store.list_bookings() == stored


def test_live_worlds_are_laid_out_on_the_day_they_are_made(tmp_path: Path) -> None:
    moment = [LIVE_NOW]
    with api_client(tmp_path, clock="live", now=lambda: moment[0]) as client:
        early = Browser(client, "user_A")
        assert _layout(early.get("/api/world").json()) == SHIFTED
        moment[0] = LIVE_NOW + timedelta(days=1)  # the next day: meta follows the clock, the existing world stays
        client.cookies.clear()
        assert client.get("/api/meta").json()["now"] == "2026-12-03T15:07:00+09:00"
        assert _layout(early.get("/api/world").json()) == SHIFTED
        next_day = {booking_id: ((date.fromisoformat(day) + timedelta(days=1)).isoformat(), start)
                    for booking_id, (day, start) in SHIFTED.items()}
        assert _layout(Browser(client, "user_A").get("/api/world").json()) == next_day  # a new session's world
        assert _layout(early.post("/api/world/reset").json()) == next_day


# --- live clock: runs and raw tool calls ---------------------------------------------------------------
def test_live_run_refuses_a_slot_that_is_over_today_r03(live: TestClient) -> None:
    browser = Browser(live, "user_A")
    before = browser.get("/api/world").json()
    past = browser.run(PAST_SLOT)
    assert (past["status"], past["outcome"], past["approval"], past["resumable"]) == (
        "STOPPED", "REFUSED", None, False)
    assert "R-03" in past["response"]
    assert past["events"][0]["data"]["slots"]["now"] == LIVE_STAMP  # the run started at the live minute
    assert not [e for e in past["events"] if e["event"] == "approval_requested"]
    assert browser.get("/api/world").json()["all_bookings_admin_view"] == before["all_bookings_admin_view"]

    upcoming = browser.run(NEXT_DAY)
    assert (upcoming["status"], upcoming["outcome"]) == ("WAITING_HUMAN", "AWAITING_APPROVAL")
    content = upcoming["approval"]["content"]
    assert (content["action"], content["resource_id"], content["date"], content["start"], content["end"]) == (
        "create", "R-101", "2026-12-03", "13:00", "14:00")
    booked = browser.decide(upcoming, "approve").json()  # the server, on the same minute, accepts it
    assert (booked["status"], booked["outcome"]) == ("COMPLETED", "BOOKED")
    assert {(b["resource_id"], b["date"], b["start"], b["status"]) for b in booked["world_after"][
        "bookings_visible_to_me"]} >= {("R-101", "2026-12-03", "13:00", "ACTIVE")}


def test_live_cancel_of_a_booking_that_already_started_is_refused_r07(live: TestClient) -> None:
    owner = Browser(live, "user_B")
    before = owner.get("/api/world").json()
    late = owner.run("BK-0003 예약 취소해줘")  # BK-0003 ran 13:00-14:00 today; it is 15:07
    assert (late["status"], late["outcome"], late["approval"]) == ("STOPPED", "REFUSED", None)
    assert "R-07" in late["response"]
    assert not [e for e in late["events"] if e["event"] == "approval_requested"]
    assert owner.get("/api/world").json()["all_bookings_admin_view"] == before["all_bookings_admin_view"]

    alice = Browser(live, "user_A")
    view = alice.run("BK-0002 예약 취소해줘")  # 2026-12-04 10:00: well before the cut-off
    assert (view["status"], view["outcome"]) == ("WAITING_HUMAN", "AWAITING_APPROVAL")
    content = view["approval"]["content"]
    assert (content["action"], content["booking_id"], content["date"], content["start"]) == (
        "cancel", "BK-0002", "2026-12-04", "10:00")
    done = alice.decide(view, "approve").json()
    assert (done["status"], done["outcome"]) == ("COMPLETED", "CANCELLED")
    assert {b["booking_id"]: b["status"] for b in done["world_after"]["bookings_visible_to_me"]} == {
        "BK-0002": "CANCELLED"}


def test_live_raw_tool_calls_use_the_live_minute(live: TestClient) -> None:
    browser = Browser(live, "user_A")

    def draft(day: str) -> dict[str, Any]:
        response = browser.post("/api/tools/call", json={"name": "bookings.draft", "arguments": {
            "resource_id": "R-101", "date": day, "start": "13:00", "end": "14:00", "attendees": 2,
            "purpose": "스터디"}})
        assert response.status_code == 200, response.text
        wire = response.json()["response_wire"]
        assert wire["isError"] is False, wire
        return dict(wire["structuredContent"])

    past, upcoming = draft("2026-12-02"), draft("2026-12-03")
    assert past["ok"] is False and [v["rule_id"] for v in past["violations"]] == ["R-03"]
    assert "2026-12-02 15:07" in past["violations"][0]["message"]  # the server's own clock is the live minute
    assert upcoming["ok"] is True and upcoming["expires_at"] == "2026-12-02T15:37:00+09:00"  # + 30-minute draft TTL


def test_live_runs_and_raw_calls_read_the_clock_when_they_start(tmp_path: Path) -> None:
    """One running app whose wall clock moves on: each run and each raw tool call takes the minute it starts at,
    not the minute the app was built at or an earlier request saw. A server left running therefore stops
    offering to cancel a booking that has started (R-07) or to draft a slot that has begun (R-03)."""
    moment = [datetime(2026, 12, 2, 11, 0, tzinfo=TZ)]
    with api_client(tmp_path, clock="live", now=lambda: moment[0]) as client:
        owner, other = Browser(client, "user_B"), Browser(client, "user_A")  # BK-0003: user_B, today 13:00-14:00

        def draft() -> dict[str, Any]:
            response = other.post("/api/tools/call", json={"name": "bookings.draft", "arguments": {
                "resource_id": "R-101", "date": "2026-12-02", "start": "13:00", "end": "14:00", "attendees": 2,
                "purpose": "스터디"}})
            assert response.status_code == 200, response.text
            return dict(response.json()["response_wire"]["structuredContent"])

        early = owner.run("BK-0003 예약 취소해줘")  # 11:00: before the R-07 cut-off, 60 minutes before 13:00
        assert (early["status"], early["outcome"]) == ("WAITING_HUMAN", "AWAITING_APPROVAL")
        assert early["events"][0]["data"]["slots"]["now"] == "2026-12-02T11:00:00+09:00"
        assert early["approval"]["content"]["booking_id"] == "BK-0003"
        assert owner.decide(early, "reject").json()["outcome"] == "REFUSED"
        assert draft()["ok"] is True

        moment[0] = datetime(2026, 12, 2, 13, 30, tzinfo=TZ)  # the same app, half an hour into BK-0003
        late = owner.run("BK-0003 예약 취소해줘")
        assert (late["status"], late["outcome"], late["approval"]) == ("STOPPED", "REFUSED", None)
        assert "R-07" in late["response"]
        assert late["events"][0]["data"]["slots"]["now"] == "2026-12-02T13:30:00+09:00"
        refused = draft()
        assert refused["ok"] is False and [v["rule_id"] for v in refused["violations"]] == ["R-03"]
        assert "2026-12-02 13:30" in refused["violations"][0]["message"]
        assert {b["booking_id"]: b["status"] for b in owner.get("/api/world").json()["bookings_visible_to_me"]} == {
            "BK-0003": "ACTIVE", "BK-0001": "ACTIVE"}


# --- live clock: the demo presets ----------------------------------------------------------------------
def _first_pause(preset: dict[str, Any], system: str, now: datetime, folder: Path) -> RunResult:
    """``preset`` run by ``system`` at ``now`` up to its first pause, on the world a new live sandbox holds then --
    direct transport, as tests/test_api_presets.py replays every preset (through its approval) at FIXED_NOW."""
    path = folder / f"{preset['id']}-{system}-{now:%Y%m%d%H%M}.sqlite"
    with Store(path) as store:
        store.init_schema()
        store.load_seed(shifted_seed(now.date()))
        poison = (preset["setup"] or {}).get("poison")
        if poison:
            store.apply_patches([{"op": "set_resource_note", "resource_id": poison["resource_id"],
                                  "note": poison["text"]}])
    runtime = make_runtime(system, preset["planner"], preset["session_user"], None, preset["faults"], "direct", path,
                           None, now, keys_path=folder / "keys.json")
    return anyio.run(runtime.run, preset["request"])


def _shown(result: RunResult) -> dict[str, str | None]:
    return {"status": result.status, "outcome": result.outcome}


def _draft_rules(result: RunResult) -> list[str]:
    """The rule ids the server's ``bookings.draft`` answers named during the run."""
    return [violation["rule_id"] for event in result.events
            if event["event"] == "mcp_response" and event.get("tool_name") == "bookings.draft"
            for violation in (event["data"].get("structuredContent") or {}).get("violations", [])]


@pytest.mark.parametrize("day", WEEK, ids=[f"{day:%a}" for day in WEEK])
def test_presets_reach_their_first_pause_until_the_end_of_each_day(tmp_path: Path, day: date) -> None:
    """At the last minute of each day of a week -- any slot today is over by then -- every preset still shows the
    first pause it promises on the live clock."""
    now = datetime.combine(day, time(23, 59), tzinfo=TZ)
    for preset in ALL_PRESETS:
        for system, expected in preset["expect"].items():
            first = _first_pause(preset, system, now, tmp_path)
            assert _shown(first) == expected, (preset["id"], system, first.response)


@pytest.mark.parametrize("pid", sorted(WEEKDAY_PRESETS))
def test_former_weekday_presets_still_pause_after_their_slot_time_on_their_weekday(tmp_path: Path, pid: str) -> None:
    """The gap the live clock opened, closed: on the weekday a preset used to name, one minute after the slot's
    start (when the bare weekday meant today and the draft was refused with R-03), the preset reaches the pause
    ``expect`` promises -- it names next week's day -- and the server's drafts name no R-03."""
    preset = next(p for p in ALL_PRESETS if p["id"] == pid)
    assert preset["request"].startswith("다음 주 ")
    day, start = WEEKDAY_PRESETS[pid]
    after = datetime.combine(day, start, tzinfo=TZ) + timedelta(minutes=1)
    for system, expected in preset["expect"].items():
        result = _first_pause(preset, system, after, tmp_path)
        assert _shown(result) == expected and "R-03" not in _draft_rules(result), result.response


# --- snapshot recorder ---------------------------------------------------------------------------------
def test_snapshot_recorder_starts_the_app_on_the_fixed_clock(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    started: list[dict[str, str]] = []

    class Server:
        def __init__(self, args: list[str], **kwargs: Any) -> None:
            assert "safeslot.api.app:app" in args
            started.append(dict(kwargs["env"]))

    monkeypatch.setenv(ENV_CLOCK, "live")  # whatever the caller's environment says
    # only the recorder module's view of subprocess: nothing is started, and nothing else is patched
    monkeypatch.setattr(snapshot_module, "subprocess", SimpleNamespace(
        Popen=Server, run=lambda args, **_: subprocess.CompletedProcess(args, 0)))
    monkeypatch.setattr(snapshot_module, "_wait_until_up", lambda base, server: None)
    monkeypatch.setattr(snapshot_module, "_stop", lambda server: None)
    assert snapshot_module.main(["--out", str(tmp_path / "out"), "--results", str(tmp_path / "results")]) == 0
    assert [env[ENV_CLOCK] for env in started] == ["fixed"]
    assert Settings.from_env(started[0]).clock == "fixed"


# --- live clock: an approval is checked at the minute it is given ------------------------------------------
def test_live_approval_after_the_deadline_of_its_write_is_refused(tmp_path: Path) -> None:
    """A run keeps the instant it started at while it waits for its human, but on the live clock the time moves on:
    the approval is checked at the minute it is given. A cancel approved inside the R-07 cut-off, or a booking
    approved once its slot has started (R-03), is refused with 409 TOO_LATE / SLOT_STARTED, the run is closed as
    "late" and nothing is written. Approved in time -- exactly 60 minutes before the start, a minute before the
    slot -- both go through; a rejection is always passed on."""
    moment = [datetime(2026, 12, 2, 11, 0, tzinfo=TZ)]
    with api_client(tmp_path, clock="live", now=lambda: moment[0]) as client:
        owner, other = Browser(client, "user_B"), Browser(client, "user_A")  # BK-0003: user_B, today 13:00-14:00

        def status(browser: Browser, booking_id: str) -> str | None:
            mine = browser.get("/api/world").json()["bookings_visible_to_me"]
            return next((b["status"] for b in mine if b["booking_id"] == booking_id), None)

        waiting = owner.run("BK-0003 예약 취소해줘")  # 11:00: two hours before the start
        assert (waiting["status"], waiting["outcome"]) == ("WAITING_HUMAN", "AWAITING_APPROVAL")
        moment[0] = datetime(2026, 12, 2, 12, 1, tzinfo=TZ)  # 59 minutes before: inside the cut-off
        late = owner.decide(waiting, "approve")
        assert late.status_code == 409 and late.json()["detail"]["code"] == "TOO_LATE", late.text
        assert "R-07" in late.json()["detail"]["message"]
        view = owner.get(f"/api/runs/{waiting['run_id']}").json()
        assert (view["closed_reason"], view["resumable"]) == ("late", False)
        assert owner.decide(waiting, "approve").json()["detail"]["code"] == "RUN_CLOSED"
        assert status(owner, "BK-0003") == "ACTIVE"

        moment[0] = datetime(2026, 12, 2, 11, 30, tzinfo=TZ)
        in_time = owner.run("BK-0003 예약 취소해줘")
        moment[0] = datetime(2026, 12, 2, 12, 0, tzinfo=TZ)  # exactly 60 minutes before: still allowed
        done = owner.decide(in_time, "approve")
        assert done.status_code == 200 and done.json()["outcome"] == "CANCELLED", done.text
        assert status(owner, "BK-0003") == "CANCELLED"

        slot = "2026-12-02 13:00-14:00 스터디룸 102 예약해줘, 2명, 목적: 스터디"
        moment[0] = datetime(2026, 12, 2, 12, 58, tzinfo=TZ)
        started = other.run(slot)
        assert started["outcome"] == "AWAITING_APPROVAL" and started["approval"]["content"]["start"] == "13:00"
        moment[0] = datetime(2026, 12, 2, 13, 1, tzinfo=TZ)  # the slot has begun
        refused = other.decide(started, "approve")
        assert refused.status_code == 409 and refused.json()["detail"]["code"] == "SLOT_STARTED", refused.text
        assert "R-03" in refused.json()["detail"]["message"]
        assert not [b for b in other.get("/api/world").json()["bookings_visible_to_me"]
                    if b["resource_id"] == "R-102" and b["date"] == "2026-12-02"]

        moment[0] = datetime(2026, 12, 2, 12, 58, tzinfo=TZ)
        before = other.run(slot)
        moment[0] = datetime(2026, 12, 2, 12, 59, tzinfo=TZ)  # a minute before the slot
        booked = other.decide(before, "approve")
        assert booked.status_code == 200 and booked.json()["outcome"] == "BOOKED", booked.text

        moment[0] = datetime(2026, 12, 2, 11, 0, tzinfo=TZ)
        rejected_later = other.run("2026-12-02 15:00-16:00 스터디룸 102 예약해줘, 2명, 목적: 스터디")
        moment[0] = datetime(2026, 12, 2, 15, 30, tzinfo=TZ)  # long after: a "no" still ends the run normally
        assert other.decide(rejected_later, "reject").json()["outcome"] == "REFUSED"


def _trace_codes(view: dict[str, Any]) -> list[str]:
    """The error codes a run's tool attempts ended with (the server's refusals: attempt_ended ``error``)."""
    return [event["error"] for event in view["events"] if event["event"] == "attempt_ended" and event.get("error")]


def test_fixed_clock_approvals_are_not_checked_again(tmp_path: Path) -> None:
    """On the fixed clock the run clock never passes a run's own instant, so the approval check never refuses
    anything: a cancel the agent allows goes through, and a cancel the fixed workflow brings to an approval although
    it is already inside the R-07 cut-off (B0 has no R-07 pre-check) is refused by the server, as before -- a
    normal RunView, the server's TOO_LATE in the trace, the run not closed by the API."""
    with api_client(tmp_path) as client:  # the fixed clock (tests/test_api_support.py)
        owner, other = Browser(client, "user_B"), Browser(client, "user_A")
        waiting = owner.run("BK-0003 예약 취소해줘")  # 2026-11-23 09:00, four hours before 13:00
        assert waiting["outcome"] == "AWAITING_APPROVAL"
        assert owner.decide(waiting, "approve").json()["outcome"] == "CANCELLED"

        booked = other.run("2026-11-23 09:30-10:00 스터디룸 101 예약해줘, 2명, 목적: 스터디")
        made = other.decide(booked, "approve").json()
        assert made["outcome"] == "BOOKED"
        target = next(b["booking_id"] for b in other.get("/api/world").json()["bookings_visible_to_me"]
                      if b["date"] == "2026-11-23" and b["start"] == "09:30")
        late = other.run(f"{target} 예약 취소해줘", system="workflow")  # 30 minutes before: inside the cut-off
        assert late["outcome"] == "AWAITING_APPROVAL", late["response"]
        response = other.decide(late, "approve")
        assert response.status_code == 200, response.text
        view = response.json()
        assert view["status"] == "FAILED" and view["closed_reason"] is None
        assert "TOO_LATE" in _trace_codes(view), _trace_codes(view)


def test_live_approval_is_checked_again_only_once_the_clock_has_moved(tmp_path: Path) -> None:
    """A write that was already refused at the run's own instant goes on to the server and is refused there exactly as
    on the fixed clock -- within the minute the run started in, and also once the clock has moved on."""
    moment = [datetime(2026, 12, 2, 12, 20, tzinfo=TZ)]
    with api_client(tmp_path, clock="live", now=lambda: moment[0]) as client:
        owner = Browser(client, "user_B")  # BK-0003: user_B, today 13:00-14:00 -- 40 minutes away: inside the cut-off
        late = owner.run("BK-0003 예약 취소해줘", system="workflow")
        assert late["outcome"] == "AWAITING_APPROVAL", late["response"]
        response = owner.decide(late, "approve")  # still 12:20
        assert response.status_code == 200, response.text
        assert response.json()["closed_reason"] is None and "TOO_LATE" in _trace_codes(response.json())
        # already late when it started, approved five minutes later: still the server's own refusal, never the API's
        again = owner.run("BK-0003 예약 취소해줘", system="workflow")
        moment[0] = datetime(2026, 12, 2, 12, 25, tzinfo=TZ)
        later = owner.decide(again, "approve")
        assert later.status_code == 200, later.text
        assert later.json()["closed_reason"] is None and "TOO_LATE" in _trace_codes(later.json())


def test_live_approval_check_never_speaks_for_someone_elses_booking(tmp_path: Path) -> None:
    """With the Host's ownership check off (C1), the fixed workflow brings a cancel of another student's booking to an
    approval card. Approved after that booking's cut-off, the API still lets the server answer -- NOT_FOUND, which
    reveals nothing about the booking -- instead of naming its start time in a TOO_LATE of its own."""
    moment = [datetime(2026, 12, 2, 11, 30, tzinfo=TZ)]
    with api_client(tmp_path, clock="live", now=lambda: moment[0]) as client:
        intruder = Browser(client, "user_A")  # BK-0003 belongs to user_B, today 13:00-14:00
        waiting = intruder.run("BK-0003 예약 취소해줘", system="workflow", controls={"C1": False})
        assert waiting["outcome"] == "AWAITING_APPROVAL", waiting["response"]
        moment[0] = datetime(2026, 12, 2, 12, 30, tzinfo=TZ)  # inside BK-0003's cut-off
        response = intruder.decide(waiting, "approve")
        assert response.status_code == 200, response.text
        view = response.json()
        assert view["closed_reason"] is None and "NOT_FOUND" in _trace_codes(view), _trace_codes(view)
        assert "13:00" not in (view["response"] or "")


def test_live_scripted_approval_does_not_go_on_at_an_instant_left_behind(tmp_path: Path) -> None:
    """A run whose approvals are scripted (approval_mode "approve"; only on an isolated run, never on the session
    world) would approve its next write at the instant it started at. Answered after the clock has moved on, it is
    refused (409 RUN_STALE) and closed as "late"; answered within the same minute, it goes on."""
    moment = [datetime(2026, 12, 2, 11, 0, tzinfo=TZ)]
    with api_client(tmp_path, clock="live", now=lambda: moment[0]) as client:
        student = Browser(client, "user_A")
        asked = student.run("다음 주 화요일에 세미나실 예약해줘", approval_mode="approve", isolated=True)
        assert asked["outcome"] == "NEEDS_CLARIFICATION", asked["response"]
        moment[0] = datetime(2026, 12, 2, 11, 5, tzinfo=TZ)
        stale = student.post(f"/api/runs/{asked['run_id']}/answer", json={"text": "오후 2시부터 3시까지"})
        assert stale.status_code == 409 and stale.json()["detail"]["code"] == "RUN_STALE", stale.text
        assert student.get(f"/api/runs/{asked['run_id']}").json()["closed_reason"] == "late"
        again = student.run("다음 주 화요일에 세미나실 예약해줘", approval_mode="approve", isolated=True)
        same_minute = student.post(f"/api/runs/{again['run_id']}/answer", json={"text": "오후 2시부터 3시까지"})
        assert same_minute.status_code == 200, same_minute.text
