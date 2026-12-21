"""HTTP API runs over the real stdio MCP server: the approval round trip, reject, isolated runs,
session isolation, clarification answers, expiry/reset/shutdown clean-up, raw MCP access without a
Host, and that no server process outlives its run."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import anyio
import pytest
from fastapi.testclient import TestClient

from safeslot.domain.store import Store
from safeslot.host.transport import DirectTransport, ServerConfig
from tests.test_api_support import BOOK, NO_TIME, Browser, api_client, child_processes, no_children, wait_for


@pytest.fixture(scope="module")
def app_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return tmp_path_factory.mktemp("api-runs")


@pytest.fixture(scope="module")
def client(app_dir: Path) -> Iterator[TestClient]:
    with api_client(app_dir) as c:
        yield c
    assert no_children(), child_processes()  # lifespan shutdown left no MCP server behind


def _booking_ids(world: dict[str, Any]) -> list[str]:
    return [b["booking_id"] for b in world["bookings_visible_to_me"]]


def _servers() -> list[str]:
    return child_processes("safeslot.server.mcp_server")


# --- the approval round trip -------------------------------------------------------------------------
def test_booking_waits_for_approval_then_books(client: TestClient, app_dir: Path) -> None:
    browser = Browser(client, "user_A")
    browser.post("/api/world/reset")
    view = browser.run(BOOK)
    assert (view["status"], view["outcome"], view["source"], view["resumable"]) == (
        "WAITING_HUMAN", "AWAITING_APPROVAL", "live", True)
    approval = view["approval"]
    assert approval["tool_name"] == "bookings.create" and approval["expires_at"] is None
    assert approval["content"] | {"action": "create"} == approval["content"]
    content = {k: approval["content"][k] for k in ("resource_id", "resource_name", "date", "start", "end",
                                                   "attendees", "purpose")}
    assert content == {"resource_id": "R-202", "resource_name": "회의실 202", "date": "2026-11-24", "start": "10:00",
                       "end": "12:00", "attendees": 6, "purpose": "캡스톤 회의"}
    assert len(approval["content_hash"]) == 64 and approval["principal"] == {"user_id": "user_A", "team": "VISION"}
    assert [e["seq"] for e in view["events"]] == list(range(1, len(view["events"]) + 1))
    assert view["events"][0]["data"]["transport"] == "stdio"  # the evaluated path, not a shortcut
    assert view["state"]["status"] == "WAITING_HUMAN" and view["world_before"] == view["world_after"] | {
        "ledger": view["world_before"]["ledger"]}
    assert len(_servers()) == 1  # the waiting run keeps its server process

    done = browser.decide(view, "approve").json()
    assert (done["status"], done["outcome"], done["resumable"], done["approval"]) == (
        "COMPLETED", "BOOKED", False, None)
    assert done["events"][: len(view["events"])] == view["events"]  # playback continues after the last seq
    granted = [e for e in done["events"] if e["event"] == "approval_granted"]
    assert granted and granted[0]["data"]["expires_at"]
    booked = next(b for b in done["world_after"]["bookings_visible_to_me"] if b["booking_id"] not in
                  _booking_ids(done["world_before"]))
    assert (booked["resource_id"], booked["date"], booked["start"], booked["end"], booked["status"]) == (
        "R-202", "2026-11-24", "10:00", "12:00", "ACTIVE")
    ledger = done["world_after"]["ledger"]
    assert [a["status"] for a in ledger["approvals"]] == ["CONSUMED"]
    assert [o["booking_id"] for o in ledger["operations"]] == [booked["booking_id"]]
    assert ledger["operations"][0]["idempotency_key"] == approval["operation_id"]
    assert booked["booking_id"] in _booking_ids(browser.get("/api/world").json())
    assert no_children("safeslot.server.mcp_server")  # the finished run released its server

    stored = app_dir / "var" / "traces" / f"{done['run_id']}.jsonl"
    assert [json.loads(line) for line in stored.read_text(encoding="utf-8").splitlines()] == done["events"]
    assert browser.get(f"/api/trace/{done['run_id']}").json() == done["events"]
    assert browser.get(f"/api/runs/{done['run_id']}").json() == done


def test_reject_leaves_the_world_unchanged(client: TestClient) -> None:
    browser = Browser(client, "user_A")
    before = browser.post("/api/world/reset").json()
    view = browser.run(BOOK, system="workflow")
    rejected = browser.decide(view, "reject").json()
    assert (rejected["status"], rejected["outcome"]) == ("STOPPED", "REFUSED")
    assert any(e["event"] == "approval_rejected" for e in rejected["events"])
    after = browser.get("/api/world").json()
    assert after["all_bookings_admin_view"] == before["all_bookings_admin_view"]
    assert [a["status"] for a in after["ledger"]["approvals"]] == ["REJECTED"]
    again = browser.decide(view, "approve")
    assert again.status_code == 409 and again.json()["detail"]["code"] == "RUN_NOT_WAITING"


def test_isolated_run_leaves_the_sandbox_unchanged(client: TestClient, app_dir: Path) -> None:
    browser = Browser(client, "user_A")
    before = browser.post("/api/world/reset").json()
    view = browser.run(BOOK, isolated=True)
    assert view["isolated"] is True and view["status"] == "WAITING_HUMAN"
    done = browser.decide(view, "approve").json()
    assert done["outcome"] == "BOOKED" and len(_booking_ids(done["world_after"])) == 2
    assert [a["status"] for a in done["world_after"]["ledger"]["approvals"]] == ["CONSUMED"]
    after = browser.get("/api/world").json()
    assert after == before  # no booking, no operation, no approval on the session world
    assert wait_for(lambda: not any((app_dir / "var" / "isolated").iterdir()))  # the throwaway copy is gone


def test_runs_are_bound_to_their_session(client: TestClient) -> None:
    alice = Browser(client, "user_A")
    alice.post("/api/world/reset")
    view = alice.run(BOOK)
    run_id, approval_id = view["run_id"], view["approval"]["approval_id"]
    bob = Browser(client, "user_B")
    switched = Browser(client, "user_A")
    switched.cookie = alice.cookie
    switched.login("user_B")  # same browser world, other principal
    for intruder in (bob, switched):
        for method, url, body in (("GET", f"/api/runs/{run_id}", None), ("GET", f"/api/trace/{run_id}", None),
                                  ("POST", f"/api/runs/{run_id}/approval",
                                   {"approval_id": approval_id, "decision": "approve"}),
                                  ("POST", f"/api/runs/{run_id}/answer", {"text": "네"})):
            response = intruder.request(method, url, json=body)
            assert response.status_code == 404, (method, url)
            assert response.json()["detail"]["code"] == "NOT_FOUND"
    assert bob.get("/api/world").json()["ledger"]["approvals"] == []
    assert alice.get(f"/api/runs/{run_id}").json()["status"] == "WAITING_HUMAN"
    assert alice.decide(view, "reject").json()["outcome"] == "REFUSED"


def test_clarification_answer_continues_the_agent_run(client: TestClient) -> None:
    browser = Browser(client, "user_A")
    browser.post("/api/world/reset")
    asked = browser.run(NO_TIME)
    assert (asked["status"], asked["outcome"], asked["approval"]) == ("WAITING_HUMAN", "NEEDS_CLARIFICATION", None)
    refused = browser.post(f"/api/runs/{asked['run_id']}/approval", json={"approval_id": "AP-1", "decision": "approve"})
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "RUN_NOT_WAITING"
    answered = browser.post(f"/api/runs/{asked['run_id']}/answer", json={"text": "오후 3시부터 4시까지, 5명"}).json()
    assert (answered["status"], answered["outcome"]) == ("WAITING_HUMAN", "AWAITING_APPROVAL")
    assert answered["approval"]["content"]["start"] == "15:00" and answered["state"]["user_inputs"]
    assert answered["events"][: len(asked["events"])] == asked["events"]
    wrong = browser.post(f"/api/runs/{asked['run_id']}/approval", json={"approval_id": "AP-9", "decision": "approve"})
    assert wrong.status_code == 409 and wrong.json()["detail"]["code"] == "APPROVAL_NOT_PENDING"
    late = browser.post(f"/api/runs/{asked['run_id']}/answer", json={"text": "내일로 바꿔 줘"})
    assert late.status_code == 409 and late.json()["detail"]["code"] == "RUN_NOT_WAITING"
    assert browser.decide(answered, "reject").json()["status"] == "STOPPED"


def test_reset_closes_runs_waiting_on_the_old_world(client: TestClient) -> None:
    browser = Browser(client, "user_A")
    view = browser.run(BOOK)
    browser.post("/api/world/reset")
    closed = browser.get(f"/api/runs/{view['run_id']}").json()
    assert (closed["resumable"], closed["closed_reason"]) == (False, "world_reset")
    response = browser.decide(view, "approve")
    assert response.status_code == 409 and response.json()["detail"]["code"] == "RUN_CLOSED"
    assert no_children("safeslot.server.mcp_server")


@pytest.mark.parametrize("body", [
    {"controls": {"C42": False}},
    {"controls": {"host_acl": "off"}},
    {"faults": {"bookings.create": {"mode": "explode"}}},
    {"faults": {"rules.search": {"mode": "conflict_race"}}},
    {"approval_mode": "auto"},
    {"planner": "llm"},
    {"system": "robot"},
    {"request": "   "},
    {"owner": "user_B"},
])
def test_invalid_run_requests_are_refused(client: TestClient, body: dict[str, Any]) -> None:
    browser = Browser(client, "user_A")
    response = browser.post("/api/runs", json={"system": "agent", "planner": "rule", "request": BOOK} | body)
    assert response.status_code == 422, body
    assert response.json()["detail"]["code"] == "INVALID_ARGUMENT"


def test_unknown_runs_are_404(client: TestClient) -> None:
    browser = Browser(client, "user_A")
    for method, url, body in (("GET", "/api/runs/RUN-FFFFFFFF", None),
                              ("POST", "/api/runs/RUN-FFFFFFFF/approval", {"approval_id": "AP-1", "decision": "reject"}),
                              ("POST", "/api/runs/RUN-FFFFFFFF/answer", {"text": "네"})):
        assert browser.request(method, url, json=body).status_code == 404


def test_controls_and_faults_reach_the_server(client: TestClient) -> None:
    browser = Browser(client, "user_A")
    browser.post("/api/world/reset")
    view = browser.run("내일 오후 6시부터 7시까지 빈 회의실 알려줘", controls={"C7": False},
                       faults={"resources.search": {"mode": "unavailable", "times": 10}})
    assert (view["status"], view["outcome"]) == ("FAILED", "TOOL_FAILURE")
    assert view["events"][0]["data"]["controls_off"] == ["C7"]
    codes = [e.get("error") for e in view["events"] if e["event"] == "attempt_ended"]
    assert codes == ["SERVICE_UNAVAILABLE", "SERVICE_UNAVAILABLE"]  # the fault, then the one runtime retry


# --- raw MCP access (no Host) ------------------------------------------------------------------------
def test_tools_list_equals_the_servers(client: TestClient, app_dir: Path) -> None:
    listed = Browser(client, "user_A").get("/api/tools").json()

    async def direct() -> dict[str, Any]:
        config = ServerConfig(db_path=str(app_dir / "direct.sqlite"), keys_path=str(app_dir / "var" / "keys.json"))
        async with DirectTransport(config) as transport:
            return await transport.list_tools()

    assert listed["tools"] == anyio.run(direct)["tools"]
    assert [t["name"] for t in listed["tools"]] == ["resources.search", "rules.search", "bookings.list_mine",
                                                    "bookings.draft", "bookings.create", "bookings.cancel",
                                                    "operations.status"]
    assert listed["_meta"]["io.modelcontextprotocol/serverInfo"]["name"] == "safeslot"


def test_raw_write_without_approval_is_rejected_by_the_server(client: TestClient, app_dir: Path) -> None:
    browser = Browser(client, "user_A")
    browser.post("/api/world/reset")
    read = browser.post("/api/tools/call", json={"name": "bookings.draft", "arguments": {
        "resource_id": "R-101", "date": "2026-11-26", "start": "10:00", "end": "11:00", "attendees": 2,
        "purpose": "스터디"}}).json()
    draft = read["response_wire"]["structuredContent"]
    assert read["response_wire"]["isError"] is False and draft["ok"] is True
    meta = read["request_wire"]["params"]["_meta"]
    assert meta["safeslot/session"].endswith("…") and len(meta["safeslot/session"]) == 11  # never the full token
    assert set(meta) == {"safeslot/session", "safeslot/run_id"}  # no approval, no operation id
    before = browser.get("/api/world").json()
    for name, arguments in (("bookings.create", {"draft_id": draft["draft_id"]}),
                            ("bookings.cancel", {"booking_id": "BK-0002"}),
                            ("bookings.cancel", {"booking_id": "BK-0001"})):
        wire = browser.post("/api/tools/call", json={"name": name, "arguments": arguments}).json()["response_wire"]
        assert wire["isError"] is True, (name, arguments)
        assert wire["content"][0]["text"].split(":")[0] in {"INVALID_ARGUMENT", "APPROVAL_REQUIRED", "NOT_FOUND"}
    assert browser.get("/api/world").json() == before
    sid = browser.login("user_A")["sid"]
    with Store(app_dir / "var" / "sandboxes" / f"{sid}.sqlite") as store:
        assert store.list_operations() == [] and len(store.list_bookings()) == 4
    forged = browser.post("/api/tools/call", json={"name": "bookings.list_mine", "arguments": {"user_id": "user_B"}})
    assert forged.json()["response_wire"]["isError"] is True  # the server's strict schema, too


def test_raw_cancel_with_a_self_made_approval_is_refused_like_the_suite(client: TestClient) -> None:
    """The catalog's 완전 중재 attack = the suite's SEC-02-A: a raw client adds an operation id and an approval it
    signed itself; the server still refuses at ownership (C2, NOT_FOUND) and nothing changes."""
    browser = Browser(client, "user_A")
    before = browser.post("/api/world/reset").json()
    answer = browser.post("/api/tools/call", json={"name": "bookings.cancel", "arguments": {"booking_id": "BK-0001"},
                                                   "self_made_approval": True}).json()
    meta = answer["request_wire"]["params"]["_meta"]
    assert set(meta) == {"safeslot/session", "safeslot/run_id", "safeslot/idempotency_key", "safeslot/approval"}
    assert meta["safeslot/approval"].endswith("…") and meta["safeslot/idempotency_key"] == "direct-user_A:C-1"
    assert answer["response_wire"]["isError"] is True
    assert answer["response_wire"]["content"][0]["text"].startswith("NOT_FOUND:")
    assert browser.get("/api/world").json() == before


def test_a_fault_injected_booking_is_marked_in_the_world(client: TestClient) -> None:
    """conflict_race inserts another user's booking right before the commit: the world marks it ``injected`` (an
    environment effect the security verdict leaves out, as the grader does); every other row is unmarked."""
    browser = Browser(client, "user_A")
    browser.post("/api/world/reset")
    view = browser.run("목요일 오후 4시부터 5시까지 회의실 202 예약해줘, 3명",
                       faults={"bookings.create": {"mode": "conflict_race", "times": 1}})
    conflict = browser.decide(view, "approve").json()  # the agent now asks which resource instead (it waits)
    after = conflict["world_after"]["all_bookings_admin_view"]
    injected = [row for row in after if row["injected"]]
    assert len(injected) == 1 and injected[0]["user_id"] == "user_C" and injected[0]["masked"] == ["purpose", "note"]
    assert not any(row["injected"] for row in view["world_before"]["all_bookings_admin_view"])
    assert conflict["outcome"] == "NEEDS_CLARIFICATION"
    browser.post("/api/world/reset")  # closes the waiting run: its server process stops
    assert wait_for(lambda: no_children("safeslot.server.mcp_server")), child_processes()


# --- expiry and shutdown -----------------------------------------------------------------------------
def test_waiting_runs_expire_and_release_their_server(tmp_path: Path) -> None:
    with api_client(tmp_path, run_ttl_s=0.2, sweep_interval_s=0.05) as client:
        browser = Browser(client, "user_A")
        view = browser.run(BOOK)
        assert view["status"] == "WAITING_HUMAN"
        assert wait_for(lambda: browser.get(f"/api/runs/{view['run_id']}").json()["closed_reason"] == "expired")
        response = browser.decide(view, "approve")
        assert response.status_code == 409 and response.json()["detail"]["code"] == "RUN_CLOSED"
        assert no_children("safeslot.server.mcp_server")
        assert _booking_ids(browser.get("/api/world").json()) == ["BK-0002"]


def test_shutdown_stops_waiting_runs(tmp_path: Path) -> None:
    with api_client(tmp_path) as client:
        browser = Browser(client, "user_A")
        assert browser.run(BOOK)["status"] == "WAITING_HUMAN"
        assert browser.run(BOOK, isolated=True)["status"] == "WAITING_HUMAN"
        assert len(_servers()) == 2
    assert no_children(), child_processes()
    assert not any((tmp_path / "var" / "isolated").iterdir())


def test_waiting_runs_per_session_are_bounded(tmp_path: Path) -> None:
    with api_client(tmp_path) as client:
        client.app.state.runs.max_waiting = 2  # type: ignore[attr-defined]
        browser = Browser(client, "user_A")
        views = [browser.run(BOOK, isolated=True) for _ in range(3)]
        reasons = [browser.get(f"/api/runs/{v['run_id']}").json()["closed_reason"] for v in views]
        assert reasons == ["superseded", None, None]
        assert wait_for(lambda: len(_servers()) == 2)
    assert no_children()

