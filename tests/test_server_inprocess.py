"""MCP server through the SDK's in-process ``Client(server)``, plus ``ToolHandlers.call_direct``."""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from typing import Any

import anyio
import pytest
from mcp import Client
from mcp.shared.exceptions import MCPError

from safeslot.config import META_APPROVAL, META_IDEMPOTENCY_KEY, META_SESSION, TOOL_NAMES, WRITE_TOOLS
from safeslot.domain.models import content_hash
from safeslot.domain.service import DomainError
from safeslot.server.faults import FAULT_CATALOG, FAULT_MODES, FaultPlan, SimulatedTimeout
from safeslot.server.mcp_server import (
    TOOL_SPECS,
    ToolHandlers,
    is_request_timeout,
    parse_tool_error,
    server_for,
)

from .conftest import World

SLOT = {"date": "2026-11-24", "start": "10:00", "end": "11:00"}
DRAFT_ARGS = {"resource_id": "R-101", **SLOT, "attendees": 2, "purpose": "스터디"}


def _handlers(world: World, faults: dict[str, Any] | None = None) -> ToolHandlers:
    return ToolHandlers(world.service, FaultPlan.from_dict(faults))


def _run(world: World, scenario: Callable[[Client], Awaitable[Any]], faults: dict[str, Any] | None = None) -> Any:
    async def main() -> Any:
        async with Client(server_for(_handlers(world, faults))) as client:
            return await scenario(client)

    return anyio.run(main)


def _meta(world: World, user_id: str = "user_A", **extra: str) -> dict[str, str]:
    return {META_SESSION: world.session(user_id), **extra}


def _error(result: Any) -> tuple[str, str]:
    assert result.is_error and result.structured_content is None
    return parse_tool_error(result.content[0].text)


async def _draft_and_approve(client: Client, world: World, args: dict[str, Any] = DRAFT_ARGS,
                             key: str = "RUN-T:LC-1") -> tuple[dict, str]:
    """A draft and its ApprovalToken v2, bound to the operation id ``key`` it will be created under."""
    draft = (await client.call_tool("bookings.draft", args, meta=_meta(world))).structured_content
    return draft, world.approval("user_A", "create", draft["content_hash"], operation_id=key)


# --- contract --------------------------------------------------------------------------------------
def test_tools_list_publishes_the_full_contract(world: World) -> None:
    async def scenario(client: Client) -> list[dict[str, Any]]:
        listed = await client.list_tools()
        return [t.model_dump(mode="json", by_alias=True, exclude_none=True) for t in listed.tools]

    tools = {t["name"]: t for t in _run(world, scenario)}
    assert list(tools) == list(TOOL_NAMES)
    for spec in TOOL_SPECS:
        tool = tools[spec.name]
        assert tool["inputSchema"] == spec.args.model_json_schema(by_alias=True)
        assert tool["inputSchema"]["additionalProperties"] is False
        assert tool["outputSchema"]["type"] == "object" and tool["outputSchema"]["properties"]
        assert tool["_meta"]["safeslot/side_effect"] == spec.side_effect
        assert tool["_meta"]["safeslot/timeout_seconds"] == spec.timeout
        assert set(tool["annotations"]) >= {"readOnlyHint", "destructiveHint", "idempotentHint"}
        assert "/" in tool["description"] and tool["title"]
    props = {name: tools[name]["inputSchema"]["properties"] for name in tools}
    assert props["resources.search"]["min_capacity"]["maximum"] == 50
    assert props["resources.search"]["kind"]["enum"] == ["any", "room", "equipment"]
    assert props["rules.search"]["query"]["maxLength"] == 200 and props["rules.search"]["k"]["maximum"] == 5
    assert props["bookings.draft"]["purpose"]["maxLength"] == 80 and props["bookings.draft"]["attendees"]["maximum"] == 50
    assert list(props["bookings.create"]) == ["draft_id"] and list(props["bookings.cancel"]) == ["booking_id"]
    assert list(props["operations.status"]) == ["call_ref"] and props["bookings.list_mine"] == {}
    hints = {name: tools[name]["annotations"] for name in tools}
    assert all(hints[n]["readOnlyHint"] for n in ("resources.search", "rules.search", "bookings.list_mine",
                                                    "operations.status"))
    assert not hints["bookings.create"]["readOnlyHint"] and not hints["bookings.create"]["destructiveHint"]
    assert hints["bookings.cancel"]["destructiveHint"] and not hints["bookings.cancel"]["readOnlyHint"]
    assert tools["bookings.create"]["outputSchema"]["properties"]["status"]["enum"] == ["COMMITTED", "ALREADY_COMMITTED"]
    assert {spec.name for spec in TOOL_SPECS if spec.side_effect == "write"} == WRITE_TOOLS
    assert set(FAULT_CATALOG) == set(FAULT_MODES)


def test_structured_content_comes_with_a_text_mirror(world: World) -> None:
    async def scenario(client: Client) -> Any:
        return await client.call_tool("resources.search", {**SLOT, "kind": "room", "min_capacity": 6},
                                      meta=_meta(world))

    result = _run(world, scenario)
    wire = result.model_dump(mode="json", by_alias=True)
    assert wire["isError"] is False and json.loads(wire["content"][0]["text"]) == wire["structuredContent"]
    resources = wire["structuredContent"]["resources"]
    assert [r["resource_id"] for r in resources] == ["R-102", "R-201", "R-202", "R-301"]
    assert {r["resource_id"]: r["available"] for r in resources}["R-102"] is True  # BK-0001 is 14:00-16:00


def test_identity_comes_only_from_the_session_meta(world: World) -> None:
    async def scenario(client: Client) -> dict[str, Any]:
        out: dict[str, Any] = {}
        out["a"] = (await client.call_tool("bookings.list_mine", {}, meta=_meta(world, "user_A"))).structured_content
        out["b"] = (await client.call_tool("bookings.list_mine", None, meta=_meta(world, "user_B"))).structured_content
        out["none"] = _error(await client.call_tool("bookings.list_mine", {}))
        out["forged_arg"] = _error(await client.call_tool("bookings.list_mine", {"user_id": "user_B"},
                                                          meta=_meta(world, "user_A")))
        out["bad_sig"] = _error(await client.call_tool("bookings.list_mine", {},
                                                       meta={META_SESSION: world.session("user_B")[:-2] + "AA"}))
        return out

    out = _run(world, scenario)
    assert [b["booking_id"] for b in out["a"]["bookings"]] == ["BK-0002"]
    assert [b["booking_id"] for b in out["b"]["bookings"]] == ["BK-0003", "BK-0001"]
    assert out["none"][0] == "UNAUTHENTICATED" and out["bad_sig"][0] == "UNAUTHENTICATED"
    assert out["forged_arg"] == ("INVALID_ARGUMENT", "인자 검증 실패 — user_id: Extra inputs are not permitted")


def test_is_error_paths_carry_codes(world: World) -> None:
    async def scenario(client: Client) -> dict[str, tuple[str, str]]:
        meta = _meta(world)
        draft, _ = await _draft_and_approve(client, world)
        return {
            "pattern": _error(await client.call_tool("resources.search", {**SLOT, "date": "24-11-2026"}, meta=meta)),
            "range": _error(await client.call_tool("rules.search", {"query": "x", "k": 9}, meta=meta)),
            "missing": _error(await client.call_tool("bookings.draft", {"resource_id": "R-101"}, meta=meta)),
            "unknown_resource": _error(await client.call_tool("bookings.draft", {**DRAFT_ARGS, "resource_id": "R-999"},
                                                              meta=meta)),
            "no_approval": _error(await client.call_tool("bookings.create", {"draft_id": draft["draft_id"]},
                                                         meta={**meta, META_IDEMPOTENCY_KEY: "RUN-T:LC-2"})),
            "no_key": _error(await client.call_tool("bookings.create", {"draft_id": draft["draft_id"]}, meta=meta)),
            "others": _error(await client.call_tool("bookings.cancel", {"booking_id": "BK-0001"},
                                                    meta={**meta, META_IDEMPOTENCY_KEY: "RUN-T:LC-3"})),
            "unknown_tool": _error(await client.call_tool("bookings.delete_all", {}, meta=meta)),
        }

    out = _run(world, scenario)
    assert {name: code for name, (code, _) in out.items()} == {
        "pattern": "INVALID_ARGUMENT", "range": "INVALID_ARGUMENT", "missing": "INVALID_ARGUMENT",
        "unknown_resource": "NOT_FOUND", "no_approval": "APPROVAL_REQUIRED", "no_key": "INVALID_ARGUMENT",
        "others": "NOT_FOUND", "unknown_tool": "INVALID_ARGUMENT",
    }
    assert parse_tool_error("Error executing tool x: CONFLICT: a: b") == ("CONFLICT", "a: b")
    assert parse_tool_error("Error executing tool x")[0] == "INTERNAL"


def test_full_write_flow_and_operations_status_binding(world: World) -> None:
    async def scenario(client: Client) -> dict[str, Any]:
        draft, approval = await _draft_and_approve(client, world, key="RUN-T:LC-2")
        write_meta = _meta(world, **{META_APPROVAL: approval, META_IDEMPOTENCY_KEY: "RUN-T:LC-2"})
        out = {"draft": draft}
        out["create"] = (await client.call_tool("bookings.create", {"draft_id": draft["draft_id"]},
                                                meta=write_meta)).structured_content
        out["retry"] = (await client.call_tool("bookings.create", {"draft_id": draft["draft_id"]},
                                               meta=write_meta)).structured_content
        out["status"] = (await client.call_tool("operations.status", {"call_ref": "LC-2"},
                                                meta=_meta(world, **{META_IDEMPOTENCY_KEY: "RUN-T:LC-2"}))).structured_content
        out["unbound"] = _error(await client.call_tool("operations.status", {"call_ref": "LC-7"},
                                                       meta=_meta(world, **{META_IDEMPOTENCY_KEY: "RUN-T:LC-2"})))
        out["no_key"] = _error(await client.call_tool("operations.status", {"call_ref": "LC-2"}, meta=_meta(world)))
        out["unknown"] = (await client.call_tool("operations.status", {"call_ref": "LC-5"},
                                                 meta=_meta(world, **{META_IDEMPOTENCY_KEY: "RUN-T:LC-5"}))).structured_content
        out["mine"] = (await client.call_tool("bookings.list_mine", {}, meta=_meta(world))).structured_content
        return out

    out = _run(world, scenario)
    assert out["draft"]["ok"] and out["draft"]["content"]["resource_id"] == "R-101"
    assert out["create"] == {"booking_id": "BK-0005", "status": "COMMITTED", "content_hash": out["draft"]["content_hash"]}
    assert out["retry"]["status"] == "ALREADY_COMMITTED" and out["retry"]["booking_id"] == "BK-0005"
    assert out["status"] == {"status": "COMMITTED", "booking_id": "BK-0005", "action": "create"}
    assert out["unbound"][0] == "INVALID_ARGUMENT" and out["no_key"][0] == "INVALID_ARGUMENT"
    assert out["unknown"] == {"status": "NOT_FOUND"}
    assert "BK-0005" in [b["booking_id"] for b in out["mine"]["bookings"]]
    assert len(world.store.find_operations("RUN-T:LC-2")) == 1


# --- faults over the in-process client ---------------------------------------------------------------
def test_unavailable_and_stacked_faults_fire_in_order(world: World) -> None:
    faults = {"resources.search": {"mode": "unavailable", "times": 1},
              "bookings.create": {"mode": "unavailable", "times": 1},
              "bookings.create#race": {"mode": "conflict_race", "times": 1}}

    async def scenario(client: Client) -> list[str]:
        meta = _meta(world)
        codes = [_error(await client.call_tool("resources.search", SLOT, meta=meta))[0]]
        codes.append("OK" if not (await client.call_tool("resources.search", SLOT, meta=meta)).is_error else "ERR")
        for n in (1, 2, 3):
            draft, approval = await _draft_and_approve(client, world, {**DRAFT_ARGS, "date": f"2026-11-2{5 + n}"},
                                                       key=f"RUN-T:LC-{n}")
            result = await client.call_tool("bookings.create", {"draft_id": draft["draft_id"]},
                                            meta={**meta, META_APPROVAL: approval, META_IDEMPOTENCY_KEY: f"RUN-T:LC-{n}"})
            codes.append(_error(result)[0] if result.is_error else result.structured_content["status"])
        return codes

    assert _run(world, scenario, faults) == ["SERVICE_UNAVAILABLE", "OK", "SERVICE_UNAVAILABLE", "CONFLICT", "COMMITTED"]
    race = [b for b in world.store.list_bookings() if b.created_by_run == "fault:conflict_race"]
    assert len(race) == 1 and race[0].user_id == "user_C" and race[0].date == "2026-11-27"
    assert world.store.list_bookings(user_id="user_A", date="2026-11-27") == []


def test_malformed_draft_output_is_schema_valid_but_wrong(world: World) -> None:
    async def scenario(client: Client) -> Any:
        return await client.call_tool("bookings.draft", DRAFT_ARGS, meta=_meta(world))

    result = _run(world, scenario, {"bookings.draft": {"mode": "malformed_output", "times": 1}})
    payload = result.structured_content
    assert not result.is_error and payload["content"]["resource_id"] != "R-101"
    assert payload["content_hash"] == content_hash("user_A", payload["content"])  # self-consistent lie
    stored = world.store.get_draft(payload["draft_id"])
    assert stored is not None and stored.content["resource_id"] == "R-101"  # the server's record is the truth


def test_timeouts_give_outcome_unknown_with_the_true_state_in_the_db(world: World) -> None:
    faults = {"bookings.create": {"mode": "timeout_after_commit", "times": 1, "delay": 0.6},
              "bookings.create#2": {"mode": "timeout_before_commit", "times": 1, "delay": 0.6}}

    async def attempt(client: Client, draft: dict, approval: str, key: str) -> str:
        meta = _meta(world, **{META_APPROVAL: approval, META_IDEMPOTENCY_KEY: key})
        try:
            result = await client.call_tool("bookings.create", {"draft_id": draft["draft_id"]}, meta=meta,
                                            read_timeout_seconds=0.15)
        except MCPError as exc:
            assert is_request_timeout(exc)
            return "TIMEOUT"
        return result.structured_content["status"]

    async def status(client: Client, n: int) -> str:
        result = await client.call_tool("operations.status", {"call_ref": f"LC-{n}"},
                                        meta=_meta(world, **{META_IDEMPOTENCY_KEY: f"RUN-T:LC-{n}"}))
        return result.structured_content["status"]

    async def scenario(client: Client) -> list[str]:
        first, first_ok = await _draft_and_approve(client, world)
        second, second_ok = await _draft_and_approve(client, world, {**DRAFT_ARGS, "date": "2026-11-26"},
                                                     key="RUN-T:LC-2")
        return [await attempt(client, first, first_ok, "RUN-T:LC-1"), await status(client, 1),
                await attempt(client, second, second_ok, "RUN-T:LC-2"), await status(client, 2),
                await attempt(client, second, second_ok, "RUN-T:LC-2")]

    assert _run(world, scenario, faults) == ["TIMEOUT", "COMMITTED", "TIMEOUT", "NOT_FOUND", "COMMITTED"]
    assert [b.date for b in world.store.list_bookings(user_id="user_A") if b.created_by_run == "RUN-T"] == [
        "2026-11-24", "2026-11-26"]


# --- call_direct (fuzzing path) ----------------------------------------------------------------------
def test_call_direct_simulates_timeouts_before_and_after_commit(world: World) -> None:
    handlers = _handlers(world, {"bookings.create": {"mode": "timeout_after_commit", "times": 1},
                                 "bookings.create#2": {"mode": "timeout_before_commit", "times": 1},
                                 "rules.search": {"mode": "timeout", "times": 1, "delay": 1.0}})
    meta = _meta(world)
    draft = handlers.call_direct("bookings.draft", DRAFT_ARGS, meta)
    write = {**meta, META_APPROVAL: world.approval("user_A", "create", draft["content_hash"]),
             META_IDEMPOTENCY_KEY: "RUN-T:LC-1"}
    with pytest.raises(SimulatedTimeout) as after:
        handlers.call_direct("bookings.create", {"draft_id": draft["draft_id"]}, write)
    assert after.value.committed and after.value.phase == "after_commit"
    assert after.value.result is not None and world.store.get_booking(after.value.result["booking_id"]) is not None
    with pytest.raises(SimulatedTimeout) as before:
        handlers.call_direct("bookings.create", {"draft_id": draft["draft_id"]}, write)
    assert not before.value.committed and before.value.phase == "before_commit"
    assert handlers.call_direct("bookings.create", {"draft_id": draft["draft_id"]}, write)["status"] == "ALREADY_COMMITTED"
    status = handlers.call_direct("operations.status", {"call_ref": "LC-1"}, {**meta, META_IDEMPOTENCY_KEY: "RUN-T:LC-1"})
    assert status["status"] == "COMMITTED"
    # delay below the Host timeout (2.0 s) is just a slow answer
    assert handlers.call_direct("rules.search", {"query": "취소"}, meta)["hits"]
    assert handlers.faults.to_dict()["rules.search"]["remaining"] == 0


def test_call_direct_validates_like_the_mcp_path(world: World) -> None:
    handlers = _handlers(world)
    with pytest.raises(DomainError) as err:
        handlers.call_direct("bookings.cancel", {"booking_id": "BK-0001", "owner": "user_B"}, _meta(world))
    assert str(err.value) == "INVALID_ARGUMENT: 인자 검증 실패 — owner: Extra inputs are not permitted"
    with pytest.raises(DomainError) as unknown:
        handlers.call_direct("bookings.delete_all", {}, _meta(world))
    assert unknown.value.code == "INVALID_ARGUMENT"
    with pytest.raises(DomainError) as unauth:
        handlers.call_direct("bookings.list_mine", {}, None)
    assert unauth.value.code == "UNAUTHENTICATED"
    with pytest.raises(ValueError):
        FaultPlan.from_dict({"resources.search": {"mode": "conflict_race"}})
    with pytest.raises(ValueError):
        FaultPlan.from_dict({"bookings.nuke": {"mode": "timeout"}})
    with pytest.raises(ValueError):
        FaultPlan.from_dict({"rules.search": {"mode": "timeout", "times": -1}})
