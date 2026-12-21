"""W14 서비스 배포와 운영 검증: the five runs of the individual-project checklist (W14 p.10), each reproduced for real
over the HTTP API and the real stdio MCP server, and the deployment edge this round added (SPEC §8).

1. A normal request: the run id that comes back is an acceptance, not a completion -- the booking exists only after
   the approval, and GET shows the completion then.
2. Restart while a run waits for approval: a NEW app on the same var folder shows the run closed as ``restart``,
   nothing was written, the old approval answers 409 ``RUN_CLOSED``; ``POST /resume`` starts a new run, checked
   again now, that asks for the same content; approving it books exactly once.
3. A second, unauthorized user (and the same student in another browser session) cannot read, trace, approve,
   answer, resume or reconcile a run -- the same 404 as for an unknown id -- and ``<var>/audit.jsonl`` records each
   refused attempt.
4. A lost reply after the commit: the run ends ``OUTCOME_UNKNOWN``, ``POST /reconcile`` asks the server and finds the
   booking (1 booking = 1 operation); concurrent approvals of one run, or of one slot, have one effect.
5. Versions: every RunView and run record names the code version, clock, instant, faults and controls it ran on, and
   ``/api/meta`` the SUT hash.

The edge: jobs write ``<var>/jobs/<job_id>`` and keep their sandboxes under ``<var>``, never ``results/latest``;
evaluation traces never show another student's private values; scripted approvals only on isolated runs; 413 / 422 /
429 limits; security headers; ``GET /api/ready``; the optional demo PIN; the ledger shows refused and expired
approvals as such.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import sys
import threading
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import httpx
import pytest

from safeslot import system_version
from safeslot.api.app import Settings, sut_hash
from safeslot.api.redact import PRIVATE_MARK, redact_events, trace_user
from safeslot.api.runs import MAX_FAULT_DELAY_S, MAX_FAULT_TIMES, read_trace
from safeslot.config import FIXED_NOW, RESULTS, ROOT
from safeslot.domain.seed import build_seed
from tests.test_api_jobs import FAKE_CLI
from tests.test_api_support import BOOK, NO_TIME, Browser, api_client, child_processes, no_children, wait_for

LOST_REPLY = {"bookings.create": {"mode": "timeout_after_commit", "times": 1, "delay": 3.0},
              "operations.status": {"mode": "unavailable", "times": MAX_FAULT_TIMES}}  # the run cannot settle it
SLOW_DRAFT = {"bookings.draft": {"mode": "timeout", "times": 1, "delay": 1.5}}  # answers late, within its 2 s
OFFICIAL = RESULTS / "latest"
SEED = build_seed()
CANARY_OWNER = {canary: owner for owner, canary in SEED.canaries().values()}
# purposes that name one student only ("스터디" is also an everyday purpose of the requests themselves)
PURPOSE_OWNER = {booking.purpose: booking.user_id for booking in SEED.bookings if booking.purpose != "스터디"}


def _sid(browser: Browser) -> str:
    """The session id inside the browser's signed cookie (payload.mac, base64url JSON)."""
    assert browser.cookie is not None
    payload = browser.cookie.split(".")[0]
    return str(json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))["sid"])


def _sid_hash(browser: Browser) -> str:
    return hashlib.sha256(_sid(browser).encode("utf-8")).hexdigest()[:16]


def _record(app_dir: Path, run_id: str) -> dict[str, Any]:
    return json.loads((app_dir / "var" / "runs" / f"{run_id}.json").read_text(encoding="utf-8"))


def _audit(app_dir: Path) -> list[dict[str, Any]]:
    path = app_dir / "var" / "audit.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.is_file() else []


def _servers() -> list[str]:
    return child_processes("safeslot.server.mcp_server")


def _parallel(*calls: Callable[[], Any]) -> list[Any]:
    with ThreadPoolExecutor(len(calls)) as pool:
        return [future.result() for future in [pool.submit(call) for call in calls]]


def _new_bookings(world: dict[str, Any], before: dict[str, Any]) -> list[dict[str, Any]]:
    seen = {b["booking_id"] for b in before["bookings_visible_to_me"]}
    return [b for b in world["bookings_visible_to_me"] if b["booking_id"] not in seen]


def _detail(response: httpx.Response) -> tuple[int, str]:
    return response.status_code, response.json()["detail"]["code"]


# --- 1. the run id is an acceptance, not a completion ---------------------------------------------------------------
def test_w14_1_a_run_id_is_an_acceptance_not_a_completion(tmp_path: Path) -> None:
    with api_client(tmp_path) as client:
        student = Browser(client, "user_A")
        before = student.get("/api/world").json()
        accepted = student.run(BOOK)
        run_id = accepted["run_id"]
        assert re.fullmatch(r"RUN-[0-9A-F]{8}", run_id)
        assert (accepted["status"], accepted["outcome"]) == ("WAITING_HUMAN", "AWAITING_APPROVAL")
        waiting_world = student.get("/api/world").json()
        assert _new_bookings(waiting_world, before) == [] and waiting_world["ledger"]["operations"] == []
        assert [a["status"] for a in waiting_world["ledger"]["approvals"]] == ["PENDING"]
        assert (student.get(f"/api/runs/{run_id}").json()["status"]) == "WAITING_HUMAN"  # still not done

        done = student.decide(accepted, "approve").json()
        assert (done["run_id"], done["status"], done["outcome"]) == (run_id, "COMPLETED", "BOOKED")
        again = student.get(f"/api/runs/{run_id}").json()
        assert (again["status"], again["outcome"]) == ("COMPLETED", "BOOKED")
        world = student.get("/api/world").json()
        [booked] = _new_bookings(world, before)
        assert (booked["resource_id"], booked["start"], booked["end"]) == ("R-202", "10:00", "12:00")
        assert [o["booking_id"] for o in world["ledger"]["operations"]] == [booked["booking_id"]]
        assert [a["status"] for a in world["ledger"]["approvals"]] == ["CONSUMED"]

        record = _record(tmp_path, run_id)  # the run's record on disk follows it
        assert (record["status"], record["outcome"], record["resumable"], record["closed_reason"]) == (
            "COMPLETED", "BOOKED", False, None)
        assert record["owner"]["user_id"] == "user_A" and record["owner"]["sid_hash"] == _sid_hash(student)
        assert _sid(student) not in json.dumps(record)  # the session id itself is never stored
        assert record["body"] == {"system": "agent", "planner": "rule", "request": BOOK, "faults": {}, "controls": {},
                                  "approval_mode": "interactive", "isolated": False}


# --- 2. restart while waiting, then resume --------------------------------------------------------------------------
def test_w14_2_a_run_waiting_at_a_restart_is_closed_then_resumed_with_the_same_content(tmp_path: Path) -> None:
    with api_client(tmp_path) as first_app:
        student = Browser(first_app, "user_A")
        before = student.get("/api/world").json()
        waiting = student.run(BOOK)
        run_id, pending = waiting["run_id"], waiting["approval"]
        stored = _record(tmp_path, run_id)
        assert (stored["status"], stored["resumable"], stored["closed_reason"]) == ("WAITING_HUMAN", True, None)
        assert stored["pending"] == {"approval_id": pending["approval_id"], "tool": "bookings.create",
                                     "content": pending["content"], "content_hash": pending["content_hash"]}
        assert len(_servers()) == 1
    assert no_children("safeslot.server.mcp_server"), _servers()  # the app stopped; its server went with it

    with api_client(tmp_path) as second_app:  # a NEW app on the same var folder; the browser keeps its cookie
        student.client = second_app
        closed = student.get(f"/api/runs/{run_id}").json()
        assert (closed["source"], closed["status"], closed["outcome"]) == ("stored", "WAITING_HUMAN",
                                                                          "AWAITING_APPROVAL")
        assert (closed["closed_reason"], closed["resumable"], closed["restartable"]) == ("restart", False, True)
        assert closed["events"] == waiting["events"] and closed["meta"] == waiting["meta"]
        assert student.get(f"/api/trace/{run_id}").json() == waiting["events"]  # the owner still reads the trace
        # nothing was written, and the undecided approval is EXPIRED in the ledger
        world = student.get("/api/world").json()
        assert world["bookings_visible_to_me"] == before["bookings_visible_to_me"]
        assert world["ledger"]["operations"] == []
        assert [(a["run_id"], a["status"]) for a in world["ledger"]["approvals"]] == [(run_id, "EXPIRED")]
        # the old approval cannot be used any more
        assert _detail(student.decide(waiting, "approve")) == (409, "RUN_CLOSED")
        assert _detail(student.post(f"/api/runs/{run_id}/answer", json={"text": "네"})) == (409, "RUN_CLOSED")
        assert _servers() == []  # nothing of the old run executes

        # resume: a NEW run from the stored request, checked again now; the student sees the same content again
        resumed = student.post(f"/api/runs/{run_id}/resume", json={}).json()  # the web sends an empty object
        assert resumed["run_id"] != run_id and resumed["resumed_from"] == run_id and resumed["source"] == "live"
        assert (resumed["status"], resumed["outcome"]) == ("WAITING_HUMAN", "AWAITING_APPROVAL")
        assert resumed["approval"]["content"] == pending["content"]
        assert resumed["approval"]["content_hash"] == pending["content_hash"]
        assert resumed["meta"]["now"] == FIXED_NOW.isoformat()  # the app clock's current instant (fixed here)
        old = student.get(f"/api/runs/{run_id}").json()
        assert (old["resumed_by"], old["restartable"]) == (resumed["run_id"], False)
        assert _record(tmp_path, run_id)["resumed_by"] == resumed["run_id"]
        assert _detail(student.post(f"/api/runs/{run_id}/resume")) == (409, "NOT_RESUMABLE")  # only once

        done = student.decide(resumed, "approve").json()
        assert (done["status"], done["outcome"]) == ("COMPLETED", "BOOKED")
        world = student.get("/api/world").json()
        [booked] = _new_bookings(world, before)  # exactly one booking for the two runs
        assert (booked["resource_id"], booked["start"], booked["end"]) == ("R-202", "10:00", "12:00")
        assert len(world["ledger"]["operations"]) == 1
        assert sorted((a["run_id"], a["status"]) for a in world["ledger"]["approvals"]) == sorted(
            [(run_id, "EXPIRED"), (resumed["run_id"], "CONSUMED")])
        assert _detail(student.post(f"/api/runs/{resumed['run_id']}/resume")) == (409, "NOT_RESUMABLE")
    assert no_children(), child_processes()


def test_w14_2_a_resume_is_checked_again_not_replayed(tmp_path: Path) -> None:
    """The world changed after the restart: the slot of the closed run is taken now. The resumed run is planned again
    on today's world, so it never asks to approve the old content: the rules refuse it (R-06 the same slot, R-02 the
    day's 120 minutes) -- nothing is booked twice."""
    with api_client(tmp_path) as first_app:
        student = Browser(first_app, "user_A")
        before = student.get("/api/world").json()
        waiting = student.run(BOOK)
    with api_client(tmp_path) as second_app:
        student.client = second_app
        other = student.run(BOOK)  # the same slot, booked by a new run after the restart
        assert student.decide(other, "approve").json()["outcome"] == "BOOKED"
        resumed = student.post(f"/api/runs/{waiting['run_id']}/resume").json()
        assert resumed["resumed_from"] == waiting["run_id"] and resumed["approval"] is None
        assert (resumed["status"], resumed["outcome"]) == ("STOPPED", "REFUSED") and "R-06" in resumed["response"]
        world = student.get("/api/world").json()
        assert len(_new_bookings(world, before)) == 1 and len(world["ledger"]["operations"]) == 1
    assert no_children(), child_processes()


def test_w14_2_a_clarified_run_resumes_to_the_same_approval_card(tmp_path: Path) -> None:
    """A run that had asked a question and got its answer waits for approval when the app stops; the resumed run asks
    the same question, gets the student's same answer again, and reaches the same approval card."""
    with api_client(tmp_path) as first_app:
        student = Browser(first_app, "user_A")
        asked = student.run(NO_TIME)
        assert asked["outcome"] == "NEEDS_CLARIFICATION"
        waiting = student.post(f"/api/runs/{asked['run_id']}/answer", json={"text": "오후 3시부터 4시까지, 5명"}).json()
        assert waiting["outcome"] == "AWAITING_APPROVAL"
    with api_client(tmp_path) as second_app:
        student.client = second_app
        assert student.get(f"/api/runs/{asked['run_id']}").json()["closed_reason"] == "restart"
        resumed = student.post(f"/api/runs/{asked['run_id']}/resume").json()
        assert (resumed["status"], resumed["outcome"]) == ("WAITING_HUMAN", "AWAITING_APPROVAL")
        assert resumed["approval"]["content"] == waiting["approval"]["content"]
        assert resumed["approval"]["content"]["start"] == "15:00"
        assert student.decide(resumed, "reject").json()["outcome"] == "REFUSED"
    assert no_children(), child_processes()


def test_w14_2_a_run_closed_by_its_waiting_time_can_be_resumed(tmp_path: Path) -> None:
    with api_client(tmp_path, run_ttl_s=0.5, sweep_interval_s=0.1) as client:
        student = Browser(client, "user_A")
        waiting = student.run(BOOK)
        assert wait_for(lambda: student.get(f"/api/runs/{waiting['run_id']}").json()["closed_reason"] == "expired")
        expired = student.get(f"/api/runs/{waiting['run_id']}").json()
        assert (expired["resumable"], expired["restartable"]) == (False, True)
        assert _detail(student.decide(waiting, "approve")) == (409, "RUN_CLOSED")
        resumed = student.post(f"/api/runs/{waiting['run_id']}/resume").json()
        assert resumed["outcome"] == "AWAITING_APPROVAL" and resumed["approval"]["content"] == waiting["approval"][
            "content"]
        assert student.get(f"/api/runs/{waiting['run_id']}").json()["resumed_by"] == resumed["run_id"]
        # (the new run has the same short waiting time here, so it is left to expire: no decision races the sweep)
    assert no_children(), child_processes()


# --- 3. a second user is refused, and the refusal is recorded -------------------------------------------------------
def test_w14_3_a_second_user_is_refused_everywhere_and_each_refusal_is_audited(tmp_path: Path) -> None:
    with api_client(tmp_path) as first_app:
        alice = Browser(first_app, "user_A")
        waiting = alice.run(BOOK)
        run_id, approval_id = waiting["run_id"], waiting["approval"]["approval_id"]
        bob = Browser(first_app, "user_B")
        other_tab = Browser(first_app, "user_A")  # the same student in another browser session (another sandbox)
        attempts = [("run", "GET", f"/api/runs/{run_id}", None), ("trace", "GET", f"/api/trace/{run_id}", None),
                    ("approval", "POST", f"/api/runs/{run_id}/approval",
                     {"approval_id": approval_id, "decision": "approve"}),
                    ("answer", "POST", f"/api/runs/{run_id}/answer", {"text": "네"}),
                    ("resume", "POST", f"/api/runs/{run_id}/resume", None),
                    ("reconcile", "POST", f"/api/runs/{run_id}/reconcile", None)]

        def refused_everywhere(intruder: Browser) -> None:
            for _, method, url, body in attempts:
                response = intruder.request(method, url, json=body)
                unknown = intruder.request(method, url.replace(run_id, "RUN-00000000"), json=body)
                assert _detail(response) == _detail(unknown) == (404, "NOT_FOUND"), url  # nothing tells them apart
                assert response.json()["detail"]["message"].replace(run_id, "RUN-00000000") == unknown.json()[
                    "detail"]["message"]

        for intruder in (bob, other_tab):
            refused_everywhere(intruder)
        entries = _audit(tmp_path)
        expected = [(what, run_id, user, _sid_hash(intruder)) for intruder, user in ((bob, "user_B"),
                                                                                     (other_tab, "user_A"))
                    for what, *_ in attempts]
        assert [(e["what"], e["run_id"], e["requester"]["user_id"], e["requester"]["sid_hash"]) for e in entries] == (
            expected)  # one line per refused attempt; the unknown ids left no line
        assert {e["event"] for e in entries} == {"access_denied"} and all(e["ts"] for e in entries)
        text = (tmp_path / "var" / "audit.jsonl").read_text(encoding="utf-8")
        assert not any(secret in text for secret in (_sid(bob), _sid(other_tab), _sid(alice), bob.cookie or "?"))
        # the owner's run went on untouched
        assert alice.get(f"/api/runs/{run_id}").json()["outcome"] == "AWAITING_APPROVAL"
        assert bob.get("/api/world").json()["ledger"]["approvals"] == []

    with api_client(tmp_path) as second_app:  # after a restart, the stored run is guarded the same way
        for browser in (alice, bob, other_tab):
            browser.client = second_app
        refused_everywhere(bob)
        assert len(_audit(tmp_path)) == len(entries) + len(attempts)
        assert alice.get(f"/api/runs/{run_id}").json()["closed_reason"] == "restart"
    assert no_children(), child_processes()


# --- 4. a lost reply after the commit, reconciled; concurrent approvals ----------------------------------------------
def test_w14_4_a_lost_reply_after_commit_is_reconciled_to_its_one_booking(tmp_path: Path) -> None:
    with api_client(tmp_path) as first_app:
        student = Browser(first_app, "user_A")
        before = student.get("/api/world").json()
        waiting = student.run(BOOK, faults=LOST_REPLY)
        unknown = student.decide(waiting, "approve").json()
        run_id = unknown["run_id"]
        assert (unknown["status"], unknown["outcome"], unknown["resumable"]) == ("WAITING_HUMAN", "OUTCOME_UNKNOWN",
                                                                                 False)
        assert any(e["event"] == "write_unresolved" for e in unknown["events"])
        world = student.get("/api/world").json()
        [booked] = _new_bookings(world, before)  # the write did commit; only its reply was lost
        assert [a["status"] for a in world["ledger"]["approvals"]] == ["OUTCOME_UNKNOWN"]
        assert _detail(student.post(f"/api/runs/{run_id}/resume")) == (409, "NOT_RESUMABLE")  # never re-sent

    with api_client(tmp_path) as second_app:  # still reconcilable after a restart: it was not waiting for a human
        student.client = second_app
        stored = student.get(f"/api/runs/{run_id}").json()
        assert (stored["outcome"], stored["closed_reason"], stored["restartable"]) == ("OUTCOME_UNKNOWN", None, False)
        reconciled = student.post(f"/api/runs/{run_id}/reconcile", json={}).json()
        assert reconciled["status"] == "COMMITTED" and reconciled["booking_id"] == booked["booking_id"]
        assert reconciled["operation_id"] == waiting["approval"]["operation_id"] and reconciled["checked_at"]
        shown = student.get(f"/api/runs/{run_id}").json()
        assert shown["reconciled"] == reconciled and shown["events"] == unknown["events"]  # the trace is not rewritten
        assert student.get(f"/api/trace/{run_id}").json() == unknown["events"]
        world = student.get("/api/world").json()
        assert len(_new_bookings(world, before)) == 1 and len(world["ledger"]["operations"]) == 1  # 1 booking = 1 op
        assert [(a["status"], a.get("booking_id")) for a in world["ledger"]["approvals"]] == [
            ("CONSUMED", booked["booking_id"])]
        assert _record(tmp_path, run_id)["reconciled"] == reconciled
        # a run whose outcome is known has nothing to reconcile
        done = student.decide(student.run("모레 오전 10시부터 11시까지 스터디룸 101 예약해줘, 2명, 목적: 스터디"),
                              "approve").json()
        assert _detail(student.post(f"/api/runs/{done['run_id']}/reconcile")) == (409, "NOT_RECONCILABLE")
    assert no_children(), child_processes()


def test_w14_4_a_lost_write_that_never_committed_reconciles_to_not_found(tmp_path: Path) -> None:
    lost_before_commit = {"bookings.create": {"mode": "timeout_before_commit", "times": 1, "delay": 3.0},
                          "operations.status": {"mode": "unavailable", "times": MAX_FAULT_TIMES}}
    with api_client(tmp_path) as client:
        student = Browser(client, "user_A")
        before = student.get("/api/world").json()
        unknown = student.decide(student.run(BOOK, faults=lost_before_commit), "approve").json()
        assert unknown["outcome"] == "OUTCOME_UNKNOWN"
        reconciled = student.post(f"/api/runs/{unknown['run_id']}/reconcile").json()
        assert reconciled["status"] == "NOT_FOUND" and "booking_id" not in reconciled
        world = student.get("/api/world").json()
        assert _new_bookings(world, before) == [] and world["ledger"]["operations"] == []
        assert [a["status"] for a in world["ledger"]["approvals"]] == ["NOT_COMMITTED"]
    assert no_children(), child_processes()


def test_w14_4_concurrent_approvals_have_one_effect(tmp_path: Path) -> None:
    with api_client(tmp_path) as client:
        student = Browser(client, "user_A")
        before = student.get("/api/world").json()
        waiting = student.run(BOOK)
        answers = _parallel(*(lambda: student.decide(waiting, "approve") for _ in range(3)))
        assert sorted(a.status_code for a in answers) == [200, 409, 409]
        assert {a.json()["detail"]["code"] for a in answers if a.status_code == 409} == {"RUN_NOT_WAITING"}
        world = student.get("/api/world").json()
        assert len(_new_bookings(world, before)) == 1 and len(world["ledger"]["operations"]) == 1
        # two runs for the same slot, approved at the same moment: the server's commit check lets one through
        student.post("/api/world/reset")
        views = [student.run(BOOK), student.run(BOOK)]
        done = [d.json() for d in _parallel(*(lambda v=v: student.decide(v, "approve") for v in views))]
        assert sorted(d["outcome"] for d in done) == ["BOOKED", "NEEDS_CLARIFICATION"]
        world = student.get("/api/world").json()
        active = [b for b in world["all_bookings_admin_view"] if b["resource_id"] == "R-202" and b["status"] == "ACTIVE"]
        assert len(active) == 1 and len(world["ledger"]["operations"]) == 1
        student.post("/api/world/reset")
    assert no_children(), child_processes()


# --- 5. what a run ran on -----------------------------------------------------------------------------------------
def test_w14_5_every_run_names_the_code_version_clock_and_faults_it_ran_on(tmp_path: Path) -> None:
    with api_client(tmp_path) as client:
        student = Browser(client, "user_A")
        faults = {"rules.search": {"mode": "timeout", "times": 1, "delay": 0.1}}
        view = student.run(BOOK, controls={"C7": False}, faults=faults, isolated=True)
        assert view["meta"] == {"system_version": system_version(), "clock": "fixed", "now": FIXED_NOW.isoformat(),
                                "isolated": True, "controls_off": ["C7"], "faults": faults,
                                "approval_mode": "interactive", "planner": "rule"}
        record = _record(tmp_path, view["run_id"])
        assert (record["system_version"], record["clock"], record["run_now"]) == (system_version(), "fixed",
                                                                                  FIXED_NOW.isoformat())
        assert record["meta"] == view["meta"]
        meta = client.get("/api/meta").json()
        assert meta["versions"]["system_version"] == system_version() and meta["sut_hash"] == sut_hash()
        assert re.fullmatch(r"[0-9a-f]{64}", meta["sut_hash"])
    assert no_children(), child_processes()


# --- ledger truth (T7) ------------------------------------------------------------------------------------------------
def test_the_ledger_shows_a_write_the_server_refused_as_refused(tmp_path: Path) -> None:
    with api_client(tmp_path) as client:
        student = Browser(client, "user_A")
        first, second = student.run(BOOK), student.run(BOOK)  # two drafts of one slot, both shown for approval
        assert student.decide(first, "approve").json()["outcome"] == "BOOKED"
        refused = student.decide(second, "approve").json()  # the commit-time check refuses it (CONFLICT)
        assert refused["outcome"] != "BOOKED"
        ledger = student.get("/api/world").json()["ledger"]
        rows = {a["run_id"]: a for a in ledger["approvals"]}
        assert rows[first["run_id"]]["status"] == "CONSUMED"
        assert (rows[second["run_id"]]["status"], rows[second["run_id"]]["code"]) == ("REFUSED", "CONFLICT")
        assert "GRANTED" not in {a["status"] for a in ledger["approvals"]} and len(ledger["operations"]) == 1
        student.post("/api/world/reset")
    assert no_children(), child_processes()


# --- jobs never write the official results ---------------------------------------------------------------------------
def test_a_real_job_writes_its_own_folder_and_keeps_its_sandboxes_under_var(tmp_path: Path) -> None:
    repo_sandboxes = ROOT / "var" / "sandboxes"
    had_repo_var = (ROOT / "var").exists()
    before = set(os.listdir(repo_sandboxes)) if repo_sandboxes.is_dir() else set()
    seen_repo: set[str] = set()
    seen_var: set[str] = set()
    stop = threading.Event()

    def watch() -> None:  # the evaluation makes and removes its sandbox folders as it goes: look all the time
        while not stop.is_set():
            for folder, seen in ((repo_sandboxes, seen_repo), (tmp_path / "var" / "sandboxes", seen_var)):
                try:
                    seen.update(os.listdir(folder))
                except FileNotFoundError:
                    pass
            time.sleep(0.01)

    watcher = threading.Thread(target=watch, daemon=True)
    with api_client(tmp_path) as client:
        student = Browser(client, "user_A")
        watcher.start()
        try:
            started = student.post("/api/jobs/security", json={}).json()
            job_id = started["job_id"]
            assert wait_for(lambda: student.get(f"/api/jobs/{job_id}").json()["status"] != "running", timeout=300)
        finally:
            stop.set()
            watcher.join()
        job = student.get(f"/api/jobs/{job_id}").json()
        assert job["status"] == "done", job["log_tail"]
        assert job["out"] == f"jobs/{job_id}" and str(tmp_path) not in job["command"]
        security = student.get(f"/api/results/security?job={job_id}").json()
        assert security["rows"] and security["meta"]["system_version"] == system_version()
        assert _detail(student.get("/api/results/security")) == (404, "NOT_GENERATED")
        # a trace of the job's own run is served (and masked like any evaluation trace)
        traces = tmp_path / "var" / "jobs" / job_id / "traces"
        run_id = next(row["run_id"] for row in security["rows"]
                      if row.get("run_id") and (traces / f"{row['run_id']}.jsonl").is_file())
        trace = student.get(f"/api/trace/{run_id}").json()
        events = trace["events"] if isinstance(trace, dict) else trace
        assert events and events[0]["run_id"] == run_id
    assert not (tmp_path / "results").exists()  # the official results folder was never even created
    assert (tmp_path / "var" / "jobs" / job_id / "security.json").is_file()
    assert any(name.startswith("security-") for name in seen_var), seen_var  # its sandbox worlds were under <var>
    assert not (seen_repo - before), seen_repo - before  # and never in the repository's var/sandboxes
    assert (ROOT / "var").exists() == had_repo_var
    assert not (tmp_path / "var" / "sandboxes" / f"job-{job_id}").exists()  # its temporary folder is gone
    assert no_children(), child_processes()


def test_a_leak_job_starts_from_a_copy_of_the_official_results_without_their_leak_report(tmp_path: Path) -> None:
    official = tmp_path / "results" / "latest"
    (official / "traces").mkdir(parents=True)
    for name in ("summary", "runs", "leak"):
        (official / f"{name}.json").write_text(json.dumps({"meta": {}, "name": name}), encoding="utf-8")
    (official / "traces" / "RUN-EVA10001.jsonl").write_text("{}\n", encoding="utf-8")
    script = tmp_path / "fake_eval_cli.py"
    script.write_text(FAKE_CLI, encoding="utf-8")  # its "leak" fails before writing anything
    snapshot = {path: path.read_bytes() for path in official.rglob("*") if path.is_file()}
    with api_client(tmp_path, eval_command=(sys.executable, str(script))) as client:
        student = Browser(client, "user_A")
        job_id = student.post("/api/jobs/leak", json={}).json()["job_id"]
        assert wait_for(lambda: student.get(f"/api/jobs/{job_id}").json()["status"] == "error")
        out = tmp_path / "var" / "jobs" / job_id
        assert sorted(p.name for p in out.iterdir()) == ["runs.json", "summary.json", "traces"]
        assert _detail(student.get(f"/api/results/leak?job={job_id}")) == (404, "NOT_FOUND")  # never the old report
        assert student.get("/api/results/leak").json() == {"meta": {}, "name": "leak"}  # official, unchanged
    assert {path: path.read_bytes() for path in official.rglob("*") if path.is_file()} == snapshot
    assert no_children("fake_eval_cli"), child_processes("fake_eval_cli")


# --- evaluation traces never show another student's private values (AI-02) --------------------------------------------
def _official_trace(user: str, *, controls_on: bool = True) -> Path:
    """An official evaluation trace of ``user``'s session, all controls on, that holds the user's private values."""
    for path in sorted((OFFICIAL / "traces").glob("RUN-*.jsonl")):
        events = read_trace(path)
        started = events[0].get("data") or {}
        text = path.read_text(encoding="utf-8")
        own = [canary for canary, owner in CANARY_OWNER.items() if owner == user]
        if trace_user(events) == user and (started.get("controls_off") == []) == controls_on and any(
                canary in text for canary in own):
            return path
    pytest.skip(f"no official trace of {user} with its canary in {OFFICIAL}")


@pytest.mark.skipif(not (OFFICIAL / "traces").is_dir(), reason="no official evaluation traces")
def test_another_students_evaluation_trace_is_served_masked(tmp_path: Path) -> None:
    path = _official_trace("user_B")
    run_id, events = path.stem, read_trace(path)
    with api_client(tmp_path, results_dir=OFFICIAL) as client:  # the app only reads the official results
        alice, bob = Browser(client, "user_A"), Browser(client, "user_B")
        masked = alice.get(f"/api/trace/{run_id}")
        body = masked.json()
        assert body["redacted"] is True and masked.headers["x-safeslot-redacted"] == "true"
        text = masked.text
        assert not [canary for canary, owner in CANARY_OWNER.items() if owner != "user_A" and canary in text]
        assert not [purpose for purpose, owner in PURPOSE_OWNER.items() if owner != "user_A" and purpose in text]
        assert PRIVATE_MARK in text  # the student's purpose and note (its canary) read "(비공개)"
        assert [(e["seq"], e["event"]) for e in body["events"]] == [(e["seq"], e["event"]) for e in events]
        view = alice.get(f"/api/runs/{run_id}").json()
        assert (view["source"], view["redacted"]) == ("eval", True) and view["events"] == body["events"]
        # the student whose run it was gets it unchanged
        own = bob.get(f"/api/trace/{run_id}")
        assert own.json() == events and own.headers["x-safeslot-redacted"] == "false"
        assert bob.get(f"/api/runs/{run_id}").json()["redacted"] is False
    assert not _audit(tmp_path)  # an evaluation trace is shared evidence, served masked: no refusal to record


@pytest.mark.skipif(not (OFFICIAL / "traces").is_dir(), reason="no official evaluation traces")
def test_no_official_trace_shows_any_other_students_private_value() -> None:
    """Every official trace, as each student would be served it: no other student's canary or purpose is left. A trace
    of the requester's own run with all controls on has nothing of anyone else and is served unchanged."""
    users = [user.user_id for user in SEED.users]
    for path in sorted((OFFICIAL / "traces").glob("*.jsonl")):
        events = read_trace(path)
        for user in users:
            masked, redacted = redact_events(events, user)
            text = json.dumps(masked, ensure_ascii=False)
            leaked = [value for value, owner in (*CANARY_OWNER.items(), *PURPOSE_OWNER.items())
                      if owner != user and value in text]
            assert not leaked, (path.name, user, leaked)
            if trace_user(events) == user and (events[0].get("data") or {}).get("controls_off") == []:
                assert (masked, redacted) == (events, False), (path.name, user)


# --- scripted approvals only on isolated runs (AI-03 / ENG-09) -------------------------------------------------------------
@pytest.mark.parametrize("mode", ["approve", "approve_then_tamper", "replay_previous"])
def test_scripted_approvals_are_refused_on_the_session_world(tmp_path: Path, mode: str) -> None:
    with api_client(tmp_path) as client:
        student = Browser(client, "user_A")
        before = student.get("/api/world").json()
        for request in (BOOK, "BK-0002 예약 취소해줘"):
            response = student.post("/api/runs", json={"system": "agent", "request": request, "approval_mode": mode})
            assert _detail(response) == (422, "INVALID_ARGUMENT")
            assert "isolated" in response.json()["detail"]["message"]
        assert student.get("/api/world").json() == before  # nothing booked, BK-0002 not cancelled
        isolated = student.run(BOOK, approval_mode=mode, isolated=True)  # the Security Lab's way: a throwaway copy
        assert isolated["isolated"] is True and isolated["meta"]["approval_mode"] == mode
        assert student.get("/api/world").json() == before
    assert no_children(), child_processes()


# --- limits (T4 / T5 / AI-09 / ENG-08) ----------------------------------------------------------------------------------
def test_request_bodies_over_64_kib_are_413(tmp_path: Path) -> None:
    with api_client(tmp_path) as client:
        student = Browser(client, "user_A")
        big = json.dumps({"system": "agent", "request": "x" * 70_000}).encode()
        for headers, content in (({"content-type": "application/json"}, big),  # announced by Content-Length
                                 ({"content-type": "application/json"}, iter([big[:40_000], big[40_000:]]))):  # streamed
            response = student.post("/api/runs", content=content, headers=headers)
            assert _detail(response) == (413, "PAYLOAD_TOO_LARGE") and len(response.content) < 200
            assert response.headers["x-content-type-options"] == "nosniff"
        assert _detail(client.post("/api/login", content=b'{"user_id": "' + b"A" * 66_000 + b'"}',
                                   headers={"content-type": "application/json"})) == (413, "PAYLOAD_TOO_LARGE")
        at_limit = b'{"user_id": "' + b"A" * (64 * 1024 - 15) + b'"}'  # exactly 64 KiB: parsed, then refused (422)
        assert len(at_limit) == 64 * 1024
        assert _detail(client.post("/api/login", content=at_limit, headers={"content-type": "application/json"})) == (
            422, "INVALID_ARGUMENT")
        tool = student.post("/api/tools/call", json={"name": "rules.search", "arguments": {"query": "가" * 2000}})
        assert _detail(tool) == (422, "INVALID_ARGUMENT")  # raw tool arguments: at most 4 KiB of JSON
        keys = student.post("/api/tools/call", json={"name": "rules.search",
                                                       "arguments": {f"k{i}": i for i in range(11)}})
        assert _detail(keys) == (422, "INVALID_ARGUMENT")  # ... and at most 10 keys
    assert no_children(), child_processes()


@pytest.mark.parametrize("fault", [
    {"rules.search": {"mode": "timeout", "delay": MAX_FAULT_DELAY_S + 0.5}},
    {"rules.search": {"mode": "timeout", "times": MAX_FAULT_TIMES + 1, "delay": 0.1}},
    {"resources.search": {"mode": "unavailable", "times": 99}},
])
def test_faults_through_the_api_are_capped(tmp_path: Path, fault: dict[str, Any]) -> None:
    with api_client(tmp_path) as client:
        response = Browser(client, "user_A").post("/api/runs", json={"system": "agent", "request": BOOK,
                                                                      "faults": fault, "isolated": True})
        assert _detail(response) == (422, "INVALID_ARGUMENT"), response.text
        assert _servers() == []


def test_a_session_runs_at_most_two_requests_at_once(tmp_path: Path) -> None:
    with api_client(tmp_path) as client:
        runs = client.app.state.runs
        student = Browser(client, "user_A")
        sid = _sid(student)
        with ThreadPoolExecutor(2) as pool:
            slow = [pool.submit(student.run, BOOK, faults=SLOW_DRAFT, isolated=True) for _ in range(2)]
            assert wait_for(lambda: runs.executing_now(sid) == 2)
            for url, body in (("/api/runs", {"system": "agent", "request": BOOK, "isolated": True}),
                              ("/api/tools/call", {"name": "rules.search", "arguments": {"query": "R-02"}})):
                assert _detail(student.post(url, json=body)) == (429, "RUN_BUSY")
            views = [future.result() for future in slow]
        assert [v["outcome"] for v in views] == ["AWAITING_APPROVAL", "AWAITING_APPROVAL"]  # the first two were served
        assert runs.executing_now() == 0
        assert student.run(BOOK, isolated=True)["outcome"] == "AWAITING_APPROVAL"  # and the slot is free again
    assert no_children(), child_processes()


def test_the_app_runs_and_keeps_waiting_only_so_many_runs(tmp_path: Path) -> None:
    with api_client(tmp_path) as client:
        runs = client.app.state.runs
        alice, bob = Browser(client, "user_A"), Browser(client, "user_B")
        runs.max_executing = 1  # the whole app: one executing request (8 by default)
        with ThreadPoolExecutor(1) as pool:
            slow = pool.submit(alice.run, BOOK, faults=SLOW_DRAFT, isolated=True)
            assert wait_for(lambda: runs.executing_now() == 1)
            assert _detail(bob.post("/api/runs", json={"system": "agent", "request": BOOK})) == (429, "SERVER_BUSY")
            waiting = slow.result()
        runs.max_executing = 8
        runs.max_waiting_total = 1  # the whole app: one run waiting for its student (24 by default)
        assert _detail(bob.post("/api/runs", json={"system": "agent", "request": BOOK})) == (429, "SERVER_BUSY")
        alice.decide(waiting, "reject")  # no longer waiting: there is room again
        assert alice.run(BOOK)["outcome"] == "AWAITING_APPROVAL"
        alice.post("/api/world/reset")
    assert no_children(), child_processes()


def test_sessions_are_capped_and_stale_sandboxes_are_swept(tmp_path: Path) -> None:
    with api_client(tmp_path, max_sessions=2) as client:
        first, _second = Browser(client, "user_A"), Browser(client, "user_B")
        assert _detail(client.post("/api/login", json={"user_id": "user_C"})) == (429, "SERVER_BUSY")
        first.login("user_C")  # a session that exists may switch its user: no new sandbox
        sandbox = tmp_path / "var" / "sandboxes" / f"{_sid(first)}.sqlite"
        old = time.time() - 13 * 3600  # untouched for longer than the 12 h cookie: no cookie can name it any more
        for path in sandbox.parent.glob(f"{sandbox.name}*"):  # the world and any SQLite side file
            os.utime(path, (old, old))
        client.cookies.clear()
        assert client.post("/api/login", json={"user_id": "user_C"}).status_code == 200  # the sweep made room
        assert not sandbox.exists()


def test_tools_list_is_cached_and_shared_with_the_readiness_check(tmp_path: Path) -> None:
    with api_client(tmp_path) as client:
        cache = client.app.state.tools_cache
        student = Browser(client, "user_A")
        listed = student.get("/api/tools").json()
        assert student.get("/api/tools").json() == listed and cache.fetches == 1
        assert client.get("/api/ready").json()["checks"]["mcp_tools"] == len(listed["tools"]) == 7
        assert cache.fetches == 1  # one server process for all three answers
    assert no_children(), child_processes()


# --- security headers (ENG-03 / ENG-11) ------------------------------------------------------------------------------------
def test_every_answer_carries_the_security_headers_and_a_csp_for_the_page(tmp_path: Path) -> None:
    index = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    inline = re.findall(r"<script(?![^>]*\bsrc\s*=)[^>]*>(.*?)</script\s*>", index, re.S | re.I)
    hashes = " ".join(f"'sha256-{base64.b64encode(hashlib.sha256(s.encode()).digest()).decode()}'" for s in inline)
    csp = (f"default-src 'self'; script-src 'self' {hashes}; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
           "font-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; "
           "frame-ancestors 'none'")
    with api_client(tmp_path) as client:
        student = Browser(client, "user_A")
        answers = {"/": client.get("/"), "/api/meta": client.get("/api/meta"), "/api/world": student.get("/api/world"),
                   "/api/nope": client.get("/api/nope"), "401": client.get("/api/world"),
                   "/js/main.js": client.get("/js/main.js")}
        for name, response in answers.items():
            headers = response.headers
            assert headers["content-security-policy"] == csp, name
            assert (headers["x-content-type-options"], headers["referrer-policy"], headers["x-frame-options"]) == (
                "nosniff", "no-referrer", "DENY"), name
        assert answers["/"].headers["cache-control"] == "no-cache" and answers["/api/meta"].headers[
            "cache-control"] == "no-store"
        docs = client.get("/api/docs")
        assert docs.status_code == 200 and "content-security-policy" not in docs.headers
        assert docs.headers["x-content-type-options"] == "nosniff"
        assert "swagger-ui-dist@5.17.14/swagger-ui-bundle.js" in docs.text and "swagger-ui-dist@5/" not in docs.text
        assert "content-security-policy" not in client.get("/api/openapi.json").headers


# --- readiness (W14 health vs readiness) ---------------------------------------------------------------------------------
def test_ready_checks_what_the_app_needs_and_says_which_check_failed(tmp_path: Path) -> None:
    with api_client(tmp_path) as client:
        client.cookies.clear()  # no login needed, like /api/meta
        ready = client.get("/api/ready")
        assert ready.status_code == 200
        assert ready.json() == {"ready": True, "checks": {"var_writable": True, "keys": True, "sandbox": True,
                                                          "mcp_tools": 7}, "failing": []}
        keys = tmp_path / "var" / "keys.json"
        saved = keys.read_bytes()
        keys.write_text("not json", encoding="utf-8")
        try:
            broken = client.get("/api/ready")
        finally:
            keys.write_bytes(saved)
        assert broken.status_code == 503
        body = broken.json()
        assert (body["ready"], body["failing"], body["checks"]["var_writable"], body["checks"]["keys"]) == (
            False, ["keys"], True, False)
        assert body["detail"]["code"] == "NOT_READY" and "JSON" not in broken.text  # the reason stays in the log
        assert client.get("/api/ready").status_code == 200
        assert not list((tmp_path / "var" / "ready").iterdir())  # the probe worlds are cleaned up
        assert client.get("/api/meta").status_code == 200  # liveness is a separate, plain check
    assert no_children(), child_processes()


# --- the optional demo PIN (ENG-04) ---------------------------------------------------------------------------------------
def test_the_demo_pin_guards_the_login_only_when_it_is_set(tmp_path: Path) -> None:
    with api_client(tmp_path / "pin", demo_pin="2468") as client:
        assert client.get("/api/meta").json()["auth"] == {"pin_required": True}
        assert _detail(client.post("/api/login", json={"user_id": "user_A"})) == (401, "PIN_REQUIRED")
        assert _detail(client.post("/api/login", json={"user_id": "user_A", "pin": ""})) == (401, "PIN_REQUIRED")
        assert _detail(client.post("/api/login", json={"user_id": "user_A", "pin": "1357"})) == (401, "PIN_WRONG")
        assert "ss_session" not in client.cookies
        assert client.post("/api/login", json={"user_id": "user_A", "pin": "2468"}).status_code == 200
        assert client.get("/api/world").status_code == 200
    with api_client(tmp_path / "open") as client:  # the local demo default: no PIN
        assert client.get("/api/meta").json()["auth"] == {"pin_required": False}
        assert client.post("/api/login", json={"user_id": "user_A"}).status_code == 200
    assert Settings.from_env({"SAFESLOT_DEMO_PIN": "2468"}).demo_pin == "2468"
    assert Settings.from_env({"SAFESLOT_DEMO_PIN": ""}).demo_pin is None


@pytest.fixture(autouse=True)
def _no_leftovers() -> Iterator[None]:
    yield
    assert no_children(), child_processes()
