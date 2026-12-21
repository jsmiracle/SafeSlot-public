"""The three transports: one interface, identical answers (wire JSON included), real or simulated timeouts."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import anyio
import pytest

from safeslot.clock import Clock
from safeslot.config import (
    ENV_CONTROLS,
    ENV_DB,
    ENV_FAULTS,
    ENV_KEYS,
    ENV_NOW,
    FIXED_NOW,
    META_IDEMPOTENCY_KEY,
    META_SESSION,
    load_keys,
)
from safeslot.domain.store import Store
from safeslot.host.transport import (
    DirectTransport,
    InProcessTransport,
    ServerConfig,
    StdioTransport,
    TransportResult,
    tools_call_request,
)
from safeslot.security.controls import Controls
from safeslot.security.tokens import issue_session

from .host_helpers import seeded_file

FAULTS = {"rules.search": {"mode": "timeout", "times": 1, "delay": 0.6}}


def _config(tmp_path: Path, **overrides: Any) -> ServerConfig:
    fields: dict[str, Any] = {"db_path": seeded_file(tmp_path / "world.sqlite"), "keys_path": str(tmp_path / "keys.json"),
                              "faults": FAULTS}
    fields.update(overrides)
    return ServerConfig(**fields)


def _session(config: ServerConfig) -> str:
    return issue_session(load_keys(config.keys_path).session, user_id="user_A", team="VISION", run_id="RUN-TR01",
                         now=FIXED_NOW)


async def _exercise(transport: Any, session: str) -> dict[str, Any]:
    async with transport as opened:
        listed = await opened.list_tools()
        meta = {META_SESSION: session}
        timed_out = await opened.call("rules.search", {"query": "취소 마감"}, meta, 0.2)
        retried = await opened.call("rules.search", {"query": "취소 마감"}, meta, 2.0)
        refused = await opened.call("bookings.cancel", {"booking_id": "BK-0001"},
                                    {**meta, META_IDEMPOTENCY_KEY: "RUN-TR01:C-9"}, 1.5)
        unknown = await opened.call("bookings.admin_override", {"booking_id": "BK-0001"}, meta, 2.0)
        return {"tools": listed["tools"], "results": [timed_out, retried, refused, unknown]}


@pytest.mark.parametrize("kind", ["inprocess", "stdio"])
def test_transports_return_the_same_results_as_direct(tmp_path: Path, kind: str) -> None:
    (tmp_path / "d").mkdir()
    (tmp_path / "o").mkdir()
    direct_config, other_config = _config(tmp_path / "d"), _config(tmp_path / "o")
    other_cls = {"inprocess": InProcessTransport, "stdio": StdioTransport}[kind]
    direct = anyio.run(_exercise, DirectTransport(direct_config), _session(direct_config))
    other = anyio.run(_exercise, other_cls(other_config), _session(other_config))
    assert direct["tools"] == other["tools"] and len(direct["tools"]) == 7
    for mine, theirs in zip(direct["results"], other["results"], strict=True):
        assert (mine.timed_out, mine.is_error, mine.structured, mine.text, mine.wire_response) == (
            theirs.timed_out, theirs.is_error, theirs.structured, theirs.text, theirs.wire_response)
        assert mine.wire_request["params"]["_meta"] == theirs.wire_request["params"]["_meta"]
    timed_out, retried, refused, unknown = other["results"]
    assert (timed_out.timed_out, timed_out.wire_response, timed_out.text) == (True, None, "TIMEOUT")
    assert not retried.is_error and json.loads(retried.text or "") == retried.structured
    assert retried.structured is not None and retried.structured["hits"][0]["rule_id"] == "R-07"
    assert (refused.is_error, refused.structured) == (True, None) and (refused.text or "").startswith("NOT_FOUND: ")
    assert (unknown.text or "").startswith("INVALID_ARGUMENT: ")
    assert other["results"][1].latency_ms >= 0 and isinstance(timed_out, TransportResult)


def test_requests_are_recorded_with_redacted_tokens() -> None:
    request = tools_call_request("bookings.list_mine", {}, {META_SESSION: "abcdefghijklmnopqrstuvwxyz",
                                                            META_IDEMPOTENCY_KEY: "RUN-1:C-1"})
    assert request == {"method": "tools/call", "params": {"name": "bookings.list_mine", "arguments": {},
                                                          "_meta": {META_SESSION: "abcdefghij…",
                                                                    META_IDEMPOTENCY_KEY: "RUN-1:C-1"}}}


def test_server_config_is_the_only_channel_to_the_server(tmp_path: Path) -> None:
    config = _config(tmp_path, controls=Controls().without("C2"), now=FIXED_NOW)
    env = config.env()
    assert env[ENV_DB] == config.db_path and env[ENV_KEYS] == config.keys_path and env[ENV_NOW] == FIXED_NOW.isoformat()
    assert json.loads(env[ENV_CONTROLS])["server_auth"] is False and json.loads(env[ENV_FAULTS]) == FAULTS
    store = Store(config.db_path)
    handlers = config.handlers(store)
    assert handlers.service.clock is not Clock() and handlers.service.clock.now() == FIXED_NOW
    assert not handlers.service.controls.server_auth and handlers.faults.to_dict()["rules.search"]["delay"] == 0.6
    store.close()


def test_transports_must_be_opened_and_leave_a_given_store_open(tmp_path: Path) -> None:
    config = _config(tmp_path)

    async def scenario() -> None:
        with pytest.raises(RuntimeError):
            await DirectTransport(config).list_tools()
        with pytest.raises(RuntimeError):
            await InProcessTransport(config).call("bookings.list_mine", {}, {}, 1.0)
        store = Store(config.db_path)
        for cls in (DirectTransport, InProcessTransport):
            async with cls(config, store) as opened:
                await opened.list_tools()
        assert store.get_booking("BK-0001") is not None  # still open
        store.close()

    anyio.run(scenario)


def test_client_failures_map_to_lost_or_unusable_responses(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    config = _config(tmp_path)

    async def scenario() -> list[TransportResult]:
        async with InProcessTransport(config) as opened:
            client = opened._connected()  # noqa: SLF001 - the test replaces the SDK call itself

            async def broken(*args: Any, **kwargs: Any) -> Any:
                raise anyio.BrokenResourceError

            async def invalid(*args: Any, **kwargs: Any) -> Any:
                raise RuntimeError("Invalid structured content returned by tool bookings.list_mine")

            results = []
            for replacement in (broken, invalid):
                monkeypatch.setattr(client, "call_tool", replacement)
                results.append(await opened.call("bookings.list_mine", {}, {}, 1.0))
            return results

    lost, unusable = anyio.run(scenario)
    assert (lost.timed_out, lost.text) == (True, "TRANSPORT: BrokenResourceError")
    assert (unusable.timed_out, unusable.is_error, unusable.structured) == (False, False, None)
    assert "Invalid structured content" in (unusable.text or "")
