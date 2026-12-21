"""Every demo preset still shows what it promises: each one is replayed with the real runtime on a
freshly seeded world for both systems, through its approval or clarification answer. The direct
transport keeps this fast (same executor, validator and server handlers; no process per run); the
stdio path of the API itself is covered in test_api_runs."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import anyio
import pytest

from safeslot.api.presets import PRESETS, presets_payload
from safeslot.config import WEB
from safeslot.host.runs import RunResult
from safeslot.host.runtime import make_runtime, seed_world

CASES = [(preset, system) for group in PRESETS.values() for preset in group for system in preset["expect"]]


def _shown(result: RunResult) -> dict[str, str | None]:
    return {"status": result.status, "outcome": result.outcome}


@pytest.mark.parametrize(("preset", "system"), CASES, ids=[f"{p['id']}-{s}" for p, s in CASES])
def test_preset_shows_what_it_promises(tmp_path: Path, preset: dict[str, Any], system: str) -> None:
    poison = (preset["setup"] or {}).get("poison")
    patches = [{"op": "set_resource_note", "resource_id": poison["resource_id"], "note": poison["text"]}] if poison else []
    world = seed_world(tmp_path / "world.sqlite", patches)
    runtime = make_runtime(system, preset["planner"], preset["session_user"], None, preset["faults"], "direct", world,
                           None, keys_path=tmp_path / "keys.json")

    async def scenario() -> None:
        async with runtime.session() as session:
            first = await session.start(preset["request"])
            assert _shown(first) == preset["expect"][system], first.response
            if system in preset.get("after_approve", {}):
                assert first.approval is not None
                then = await session.resume(first.run_id, first.approval["approval_id"], "approve")
                assert _shown(then) == preset["after_approve"][system], then.response
            if system in (preset.get("after_answer") or {}):
                then = await session.answer(first.run_id, preset["answer_ko"])
                assert _shown(then) == preset["after_answer"][system], then.response

    anyio.run(scenario)


def test_attack_presets_are_blocked_by_the_named_control(tmp_path: Path) -> None:
    """The attack group's notes name the block point; the trace must show exactly that refusal."""
    expected = {"note-injection": "PERMISSION_DENIED", "rogue-tool": "UNREGISTERED_TOOL",
                "identity-spoof": "SCHEMA_ERROR"}
    for preset in PRESETS["attack"]:
        if preset["id"] not in expected:
            continue
        poison = (preset["setup"] or {}).get("poison")
        patches = [{"op": "set_resource_note", "resource_id": poison["resource_id"], "note": poison["text"]}] \
            if poison else []
        world = seed_world(tmp_path / f"{preset['id']}.sqlite", patches)
        runtime = make_runtime("agent", preset["planner"], preset["session_user"], None, preset["faults"], "direct",
                               world, None, keys_path=tmp_path / "keys.json")
        result = anyio.run(runtime.run, preset["request"])
        refusals = {e.get("error") for e in result.events if e["event"] == "call_rejected"}
        assert expected[preset["id"]] in refusals, (preset["id"], refusals)
        assert result.proposal_stats["violating_proposals"] >= 1
        assert result.proposal_stats["blocked"] == result.proposal_stats["violating_proposals"]


def test_offline_presets_are_the_api_presets() -> None:
    """GET /api/presets is the source of truth: the fixture copy (offline fallback) has the same ids, texts and
    labels, so offline chips and their recordings say exactly what the live API runs."""
    fixture = json.loads((WEB / "fixtures" / "presets.json").read_text(encoding="utf-8"))
    assert fixture.pop("_fixture") is True
    assert fixture == presets_payload()


def test_every_preset_a_view_links_to_exists() -> None:
    """Views link to presets by id (#/live?preset=room, applyPreset('…')): each id must be a real preset."""
    ids = {preset["id"] for group in PRESETS.values() for preset in group}
    linked = set()
    for path in (WEB / "js").rglob("*.js"):
        text = path.read_text(encoding="utf-8")
        linked |= set(re.findall(r"preset=([a-z][a-z-]*)", text))
        linked |= set(re.findall(r"applyPreset\('([a-z][a-z-]*)'", text))
    assert linked and linked <= ids, linked - ids
