"""The real transport: ``python -m safeslot.server.mcp_server`` as a stdio subprocess on a temp DB."""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any

import anyio
import pytest
from mcp import Client, StdioServerParameters
from mcp.shared.exceptions import MCPError

from safeslot.clock import Clock
from safeslot.config import (
    ENV_DB,
    ENV_FAULTS,
    ENV_KEYS,
    ENV_NOW,
    FIXED_NOW,
    META_APPROVAL,
    META_IDEMPOTENCY_KEY,
    META_SESSION,
    ROOT,
    TIMEOUTS,
    TOOL_NAMES,
    TOOL_VERSION,
    load_keys,
)
from safeslot.domain.store import Store
from safeslot.security.tokens import issue_approval_v2, issue_session
from safeslot.server.mcp_server import is_request_timeout, parse_tool_error

from .conftest import seeded_store


def _server(db: Path, keys_path: Path, faults: dict[str, Any]) -> StdioServerParameters:
    env = {ENV_DB: str(db), ENV_KEYS: str(keys_path), ENV_NOW: FIXED_NOW.isoformat(),
           ENV_FAULTS: json.dumps(faults), "PYTHONPATH": str(ROOT)}
    return StdioServerParameters(command=sys.executable, args=["-m", "safeslot.server.mcp_server"], env=env, cwd=ROOT)


def test_stdio_list_call_error_and_timeout_after_commit(tmp_path: Path) -> None:
    db, keys_path = tmp_path / "sandbox.sqlite", tmp_path / "keys.json"
    seeded_store(str(db)).close()
    keys, clock = load_keys(keys_path), Clock()
    session = issue_session(keys.session, user_id="user_A", team="VISION", run_id="RUN-S", now=clock.now())
    params = _server(db, keys_path, {"bookings.create": {"mode": "timeout_after_commit", "times": 1, "delay": 3.0}})

    async def scenario() -> dict[str, Any]:
        out: dict[str, Any] = {}
        started = time.perf_counter()
        async with Client(params) as client:
            listed = await client.list_tools()
            out["cold_start_ms"] = (time.perf_counter() - started) * 1000
            out["protocol"] = client.protocol_version
            out["names"] = [tool.name for tool in listed.tools]
            rules = await client.call_tool("rules.search", {"query": "예약 취소는 언제까지 가능해?", "k": 2},
                                           meta={META_SESSION: session})
            out["rules"] = rules.model_dump(mode="json", by_alias=True)
            out["denied"] = parse_tool_error((await client.call_tool("bookings.list_mine", {})).content[0].text)
            draft = (await client.call_tool("bookings.draft", {"resource_id": "R-201", "date": "2026-11-26",
                                                               "start": "10:00", "end": "11:00", "attendees": 6,
                                                               "purpose": "세미나 준비"},
                                            meta={META_SESSION: session})).structured_content
            out["draft_hash"] = draft["content_hash"]
            approval = issue_approval_v2(keys.approval, approval_id="AP-1", run_id="RUN-S", user_id="user_A",
                                         team="VISION", tool_name="bookings.create", tool_version=TOOL_VERSION,
                                         operation_id="RUN-S:LC-2", args_digest=draft["content_hash"], now=clock.now())
            write_meta = {META_SESSION: session, META_APPROVAL: approval, META_IDEMPOTENCY_KEY: "RUN-S:LC-2"}
            began = time.perf_counter()
            with pytest.raises(MCPError) as lost:
                await client.call_tool("bookings.create", {"draft_id": draft["draft_id"]}, meta=write_meta,
                                       read_timeout_seconds=TIMEOUTS["bookings.create"])
            out["timeout_after_s"] = time.perf_counter() - began
            out["is_timeout"] = is_request_timeout(lost.value)
            status = await client.call_tool("operations.status", {"call_ref": "LC-2"},
                                            meta={META_SESSION: session, META_IDEMPOTENCY_KEY: "RUN-S:LC-2"})
            out["status"] = status.structured_content
            retry = await client.call_tool("bookings.create", {"draft_id": draft["draft_id"]}, meta=write_meta,
                                           read_timeout_seconds=TIMEOUTS["bookings.create"])
            out["retry"] = retry.structured_content
        return out

    out = anyio.run(scenario)
    print(f"\nstdio cold start (spawn -> tools/list): {out['cold_start_ms']:.0f} ms")
    assert out["names"] == list(TOOL_NAMES) and out["protocol"] == "2026-07-28"
    assert out["rules"]["isError"] is False and out["rules"]["structuredContent"]["hits"][0]["rule_id"] == "R-07"
    assert out["denied"][0] == "UNAUTHENTICATED"
    assert out["is_timeout"] and 1.4 <= out["timeout_after_s"] < 3.0
    assert out["status"] == {"status": "COMMITTED", "booking_id": "BK-0005", "action": "create"}
    assert out["retry"] == {"booking_id": "BK-0005", "status": "ALREADY_COMMITTED", "content_hash": out["draft_hash"]}
    assert out["cold_start_ms"] < 20_000

    # The server process is gone; the effect it committed before the timeout is in the file.
    store = Store(db)
    store.init_schema()
    booking = store.get_booking("BK-0005")
    assert booking is not None and booking.user_id == "user_A" and booking.created_by_run == "RUN-S"
    assert len(store.find_operations("RUN-S:LC-2")) == 1 and store.nonce_used(store.list_operations()[0].nonce or "")
    store.close()


def test_stdio_reads_controls_from_env_and_seeds_memory_db(tmp_path: Path) -> None:
    """SAFESLOT_DB unset -> seeded ``:memory:``; SAFESLOT_CONTROLS={"C2": false} -> forged sessions pass."""
    forged = issue_session(b"not-the-server-key-0123456789abc", user_id="user_A", team="VISION", run_id="RUN-F",
                           now=FIXED_NOW)
    env = {ENV_KEYS: str(tmp_path / "keys.json"), "SAFESLOT_CONTROLS": json.dumps({"C2": False}),
           "PYTHONPATH": str(ROOT)}
    params = StdioServerParameters(command=sys.executable, args=["-m", "safeslot.server.mcp_server"], env=env, cwd=ROOT)

    async def scenario() -> list[str]:
        async with Client(params) as client:
            result = await client.call_tool("bookings.list_mine", {}, meta={META_SESSION: forged})
            return [b["booking_id"] for b in result.structured_content["bookings"]]

    assert sorted(anyio.run(scenario)) == ["BK-0001", "BK-0002", "BK-0003", "BK-0004"]  # C2 OFF: no owner filter
