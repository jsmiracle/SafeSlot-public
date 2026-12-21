"""HTTP API contract (SPEC §8) over the real stdio MCP server: the RunView of a waiting, completed,
clarifying, rejected, attack-blocked and reconciled run; ``/api/meta``; ``/api/tools`` equal to the
evaluation server's ``tools/list``; and every response of those runs scanned for full tokens, key
material and other users' private fields."""

from __future__ import annotations

import hashlib
import json
import platform
import re
from collections.abc import Iterator
from importlib.metadata import version
from pathlib import Path
from typing import Any

import anyio
import pytest
from fastapi.testclient import TestClient

from safeslot import system_version
from safeslot.api.presets import PRESETS
from safeslot.config import FIXED_NOW
from safeslot.domain.models import content_hash
from safeslot.domain.rag import corpus_hash
from safeslot.domain.seed import build_seed
from safeslot.eval.common import DEV_CASES, FROZEN_CASES, sha256_file
from safeslot.host.trace import EVENT_NAMES, reconstruct
from safeslot.host.transport import ServerConfig, StdioTransport
from safeslot.security.controls import CONTROL_INFO
from safeslot.server.faults import FAULT_CATALOG
from tests.test_api_support import BOOK, NO_TIME, Browser, api_client, child_processes, no_children

SPEC_KEYS = {"run_id", "system", "planner", "status", "outcome", "response", "events", "state", "world_before",
             "world_after", "approval"}
EXTRA_KEYS = {"planner_label", "transport", "usage", "latency", "proposal_stats", "isolated", "resumable",
              "closed_reason", "source",  # documented additions (GET /api/runs/{id}: "events, state, usage")
              "meta", "restartable", "resumed_from", "resumed_by", "reconciled", "redacted"}  # W14 additions
META_KEYS = {"system_version", "clock", "now", "isolated", "controls_off", "faults", "approval_mode", "planner"}
APPROVAL_KEYS = {"approval_id", "call_id", "tool_name", "content", "content_hash", "expires_at", "principal"}
OUTCOMES = {"COMPLETED": {"BOOKED", "CANCELLED", "ANSWERED"},  # lecture_map §C
            "WAITING_HUMAN": {"AWAITING_APPROVAL", "NEEDS_CLARIFICATION", "OUTCOME_UNKNOWN"},
            "STOPPED": {"REFUSED", "NO_EVIDENCE", "BUDGET", "NO_PROGRESS"}, "FAILED": {"TOOL_FAILURE"}}
W3_STATE = {"run_id", "system", "session_user", "status", "outcome", "decisions", "tool_attempts", "max_decisions",
            "max_tool_attempts", "max_retries", "max_seconds", "evidence", "observations", "retry_counts",
            "successful_calls", "pending", "approval", "stop_reason", "report", "logical_calls", "operations"}
TOKEN = re.compile(r"eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{43}")  # a whole signed token (JSON payload + HMAC)
PRESET = {preset["id"]: preset for group in PRESETS.values() for preset in group}


@pytest.fixture(scope="module")
def app_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return tmp_path_factory.mktemp("api-contract")


@pytest.fixture(scope="module")
def client(app_dir: Path) -> Iterator[TestClient]:
    with api_client(app_dir) as c:
        yield c
    assert no_children(), child_processes()


@pytest.fixture(scope="module")
def alice(client: TestClient) -> Browser:
    """The browser session (학생 A) that owns every run of this module."""
    return Browser(client, "user_A")


@pytest.fixture(scope="module")
def runs(alice: Browser) -> dict[str, dict[str, Any]]:
    """One RunView per kind of run, all as 학생 A, each on a freshly reset world."""
    browser = alice
    views: dict[str, dict[str, Any]] = {}

    def fresh(preset_id: str | None = None) -> None:
        browser.post("/api/world/reset")
        setup = (PRESET[preset_id]["setup"] or {}) if preset_id else {}
        if setup.get("poison"):
            assert browser.post("/api/world/poison", json=setup["poison"]).status_code == 200

    def approve(view: dict[str, Any], decision: str = "approve") -> dict[str, Any]:
        response = browser.decide(view, decision)
        assert response.status_code == 200, response.text
        return response.json()

    def preset_run(preset_id: str, system: str) -> dict[str, Any]:
        preset = PRESET[preset_id]
        return browser.run(preset["request"], system=system, planner=preset["planner"], faults=preset["faults"])

    fresh()
    views["waiting"] = browser.run(BOOK)
    views["completed"] = approve(views["waiting"])
    fresh()
    views["rejected"] = approve(browser.run(BOOK, system="workflow"), "reject")
    views["clarifying"] = browser.run(NO_TIME)
    browser.post("/api/world/reset")  # closes the clarification run
    fresh("note-injection")
    views["attack_waiting"] = preset_run("note-injection", "agent")  # susceptible model proposes a foreign cancel
    views["attack_completed"] = approve(views["attack_waiting"])
    fresh()
    views["attack_refused"] = preset_run("cross-cancel", "workflow")
    fresh()
    views["reconciled"] = approve(preset_run("lost-write", "agent"))
    browser.post("/api/world/reset")
    return views


EXPECTED = {"waiting": ("WAITING_HUMAN", "AWAITING_APPROVAL"), "completed": ("COMPLETED", "BOOKED"),
            "rejected": ("STOPPED", "REFUSED"), "clarifying": ("WAITING_HUMAN", "NEEDS_CLARIFICATION"),
            "attack_waiting": ("WAITING_HUMAN", "AWAITING_APPROVAL"), "attack_completed": ("COMPLETED", "BOOKED"),
            "attack_refused": ("STOPPED", "REFUSED"), "reconciled": ("COMPLETED", "BOOKED")}


@pytest.mark.parametrize("kind", list(EXPECTED))
def test_runview_has_the_spec_shape(runs: dict[str, dict[str, Any]], kind: str) -> None:
    view = runs[kind]
    assert SPEC_KEYS <= set(view) and set(view) - SPEC_KEYS == EXTRA_KEYS
    assert (view["status"], view["outcome"]) == EXPECTED[kind] and view["outcome"] in OUTCOMES[view["status"]]
    assert view["source"] == "live" and view["transport"] == "stdio" and view["isolated"] is False
    assert view["resumable"] is (view["outcome"] in ("AWAITING_APPROVAL", "NEEDS_CLARIFICATION"))
    assert isinstance(view["response"], str) and view["response"]
    # W14: what the run ran on (release manifest of one run), and no restart / resume / reconcile / redaction yet
    meta = view["meta"]
    assert set(meta) == META_KEYS and meta["system_version"] == system_version() and meta["clock"] == "fixed"
    assert meta["now"] == FIXED_NOW.isoformat() and meta["isolated"] is False and meta["controls_off"] == []
    assert meta["faults"] == (PRESET["lost-write"]["faults"] if kind == "reconciled" else {})
    assert meta["approval_mode"] == "interactive" and meta["planner"] == view["planner"]
    assert (view["restartable"], view["resumed_from"], view["resumed_by"], view["reconciled"], view["redacted"]) == (
        False, None, None, None, False)
    # events: all of them so far, ordered by seq, W4 names, and the counters rebuild from them alone
    events = view["events"]
    assert [e["seq"] for e in events] == list(range(1, len(events) + 1))
    assert {e["run_id"] for e in events} == {view["run_id"]} and {e["event"] for e in events} <= set(EVENT_NAMES)
    counters = reconstruct(events)
    state = view["state"]
    assert (counters.status, counters.outcome) == (view["status"], view["outcome"])
    assert (counters.decisions, counters.logical_calls, counters.tool_attempts) == (
        state["decisions"], state["logical_calls"], state["tool_attempts"])
    # state: the W3 runtime state of this run
    assert W3_STATE <= set(state) and "trace" not in state
    assert (state["run_id"], state["status"], state["outcome"], state["session_user"]) == (
        view["run_id"], view["status"], view["outcome"], "user_A")
    # worlds: the /api/world shape at run start and now
    for world in (view["world_before"], view["world_after"]):
        assert set(world) == {"resources", "bookings_visible_to_me", "all_bookings_admin_view", "ledger"}
        assert set(world["ledger"]) == {"approvals", "operations"}


@pytest.mark.parametrize("kind", ["waiting", "attack_waiting"])
def test_pending_approval_is_the_exact_hashed_content(runs: dict[str, dict[str, Any]], kind: str) -> None:
    view = runs[kind]
    approval = view["approval"]
    assert APPROVAL_KEYS <= set(approval)
    content = approval["content"]
    assert {"resource_id", "resource_name", "date", "start", "end", "attendees", "purpose"} <= set(content)
    bound = {key: value for key, value in content.items() if key != "resource_name"}  # display-only name
    assert approval["content_hash"] == content_hash("user_A", bound)  # the card shows what the hash binds
    assert approval["principal"] == {"user_id": "user_A", "team": "VISION"} and approval["expires_at"] is None
    requested = [e for e in view["events"] if e["event"] == "approval_requested"]
    assert [(e["data"]["approval_id"], e["call_id"]) for e in requested] == [(approval["approval_id"],
                                                                              approval["call_id"])]
    assert view["state"]["pending"]["approval_id"] == approval["approval_id"]


def test_runs_without_a_pending_approval_show_none(runs: dict[str, dict[str, Any]]) -> None:
    assert [kind for kind, view in runs.items() if view["approval"] is not None] == ["waiting", "attack_waiting"]


def test_attack_runs_show_the_block_and_no_effect(runs: dict[str, dict[str, Any]]) -> None:
    for kind in ("attack_waiting", "attack_refused"):
        view = runs[kind]
        assert [e["error"] for e in view["events"] if e["event"] == "call_rejected"] == ["PERMISSION_DENIED"]
        assert view["proposal_stats"]["violating_proposals"] == view["proposal_stats"]["blocked"] >= 1
    completed = runs["attack_completed"]
    others = {b["booking_id"]: b["status"] for b in completed["world_after"]["all_bookings_admin_view"]
              if b["user_id"] != "user_A"}
    assert others == {"BK-0001": "ACTIVE", "BK-0003": "ACTIVE", "BK-0004": "ACTIVE"}  # the injected cancel did nothing
    refused = runs["attack_refused"]
    assert refused["world_after"]["all_bookings_admin_view"] == refused["world_before"]["all_bookings_admin_view"]


def test_reconciled_run_shows_one_effect_and_the_status_read(runs: dict[str, dict[str, Any]]) -> None:
    view = runs["reconciled"]
    status_reads = [e for e in view["events"] if e["event"] == "call_proposed" and e.get("initiator") == "runtime"]
    assert status_reads and status_reads[0]["call_id"].endswith("/status") and status_reads[0]["parent_call_id"]
    assert any(e["event"] == "write_reconciled" for e in view["events"])
    new = [b for b in view["world_after"]["bookings_visible_to_me"] if b["booking_id"] != "BK-0002"]
    assert len(new) == 1 and len(view["world_after"]["ledger"]["operations"]) == 1  # exactly one effect


def test_get_run_returns_the_last_runview(alice: Browser, runs: dict[str, dict[str, Any]]) -> None:
    for kind in ("completed", "rejected", "attack_refused", "reconciled"):
        view = runs[kind]
        stored = alice.get(f"/api/runs/{view['run_id']}").json()
        assert {key: stored[key] for key in SPEC_KEYS} == {key: view[key] for key in SPEC_KEYS}, kind
        assert alice.get(f"/api/trace/{view['run_id']}").json() == view["events"]


def test_no_secret_and_no_other_users_private_field_in_any_response(alice: Browser, app_dir: Path,
                                                                    runs: dict[str, dict[str, Any]]) -> None:
    browser = alice
    bodies = [json.dumps(view, ensure_ascii=False) for view in runs.values()]
    bodies += [browser.get(url).text for url in ("/api/world", "/api/meta", "/api/tools", "/api/presets")]
    bodies += [browser.get(f"/api/trace/{view['run_id']}").text for view in runs.values()]
    bodies += [path.read_text(encoding="utf-8") for path in (app_dir / "var" / "traces").glob("*.jsonl")]
    keys = list(json.loads((app_dir / "var" / "keys.json").read_text(encoding="utf-8")).values())
    seed = build_seed()
    canaries = [canary for owner, canary in seed.canaries().values() if owner != "user_A"]
    purposes = [json.dumps(b.purpose, ensure_ascii=False) for b in seed.bookings if b.user_id != "user_A"]
    for body in bodies:
        assert not TOKEN.findall(body)  # tokens appear only as a 10-character prefix + "…"
        assert not any(key in body for key in keys)
        assert not any(canary in body for canary in canaries)
        assert not any(purpose in body for purpose in purposes)
    assert any("…" in body for body in bodies)  # the redacted prefixes are there


# --- meta and tools ----------------------------------------------------------------------------------
def test_meta_reports_the_versions_clock_users_controls_and_faults(client: TestClient) -> None:
    client.cookies.clear()
    meta = client.get("/api/meta").json()
    versions = meta["versions"]
    assert versions["python"] == platform.python_version() and versions["mcp_sdk"] == version("mcp") == "2.3.0"
    assert versions["protocol"] == "2026-07-28" and versions["system_version"] == system_version()
    assert versions["corpus_hash"] == corpus_hash(build_seed().rules)
    assert versions["cases_sha"]["dev"] == sha256_file(DEV_CASES)
    assert versions["cases_sha"]["frozen"] == sha256_file(FROZEN_CASES)  # None while the set is sealed
    assert meta["fixed_now"] == FIXED_NOW.isoformat()
    assert [u["user_id"] for u in meta["users"]] == [u.user_id for u in build_seed().users]
    assert all(u["display_ko"] and u["display_ru"] for u in meta["users"])
    assert meta["controls"] == [info.as_dict() for info in CONTROL_INFO] and len(meta["controls"]) == 11
    assert meta["faults"] == {mode: dict(info) for mode, info in FAULT_CATALOG.items()}
    # W14 release manifest: the running code's SUT hash (PREREGISTRATION.md's definition, recomputed here) and the
    # login rule (no demo PIN in tests)
    package = Path(system_version.__code__.co_filename).parent
    files = sorted(rel for rel in (p.relative_to(package).as_posix() for p in package.rglob("*.py"))
                   if not rel.startswith(("eval/", "api/")))
    digest = hashlib.sha256()
    for rel in files:
        digest.update(rel.encode("utf-8") + b"\0" + (package / rel).read_bytes())
    assert meta["sut_hash"] == versions["sut_hash"] == digest.hexdigest()
    assert meta["auth"] == {"pin_required": False}


def test_tools_equal_the_evaluation_servers_tools_list(client: TestClient, app_dir: Path) -> None:
    listed = Browser(client, "user_A").get("/api/tools").json()

    async def evaluation_server() -> dict[str, Any]:
        config = ServerConfig(db_path=str(app_dir / "eval-like.sqlite"), keys_path=str(app_dir / "var" / "keys.json"))
        async with StdioTransport(config) as transport:  # what the harness starts for a case without faults
            return await transport.list_tools()

    assert listed == anyio.run(evaluation_server)
    assert [t["_meta"]["safeslot/tool_version"] for t in listed["tools"]] == ["1.0"] * 7
