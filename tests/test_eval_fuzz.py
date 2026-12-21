"""Invariant fuzzing (eval/fuzz.py): the oracle sees planted violations, every control on breaks nothing, a
control switched off is found with a shrunk counterexample, an undetected one gets a reason and a probe."""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from typing import Any

import pytest

from safeslot.domain.models import Booking, Operation, Refusal
from safeslot.eval import fuzz
from safeslot.eval.common import Progress
from safeslot.security.controls import Controls


def booking(booking_id: str, user: str, start: str, end: str) -> Booking:
    return Booking(booking_id=booking_id, user_id=user, resource_id="R-101", date="2026-11-26", start=start, end=end,
                   attendees=1, purpose="합성", created_by_run="seed", created_at=None)


def operation(op_id: str, booking_id: str, key: str, user: str = "user_A") -> Operation:
    return Operation(op_id=op_id, idempotency_key=key, action="create", user_id=user, booking_id=booking_id,
                     content_hash="0" * 64, approval_id=None, nonce=f"n-{op_id}", run_id="RUN-F0001",
                     created_at="2026-11-23T09:00:00+09:00")


def test_the_oracle_sees_planted_violations(tmp_path: Path) -> None:
    async def scenario() -> list[tuple[str, str]]:
        world = await fuzz.open_world(Controls(), tmp_path / "keys.json")
        try:
            assert fuzz.check_invariants(world) == []  # the seed world is clean
            store = world.store
            store.insert_booking(booking("BK-0101", "user_A", "10:00", "11:00"))
            store.insert_booking(booking("BK-0102", "user_C", "10:30", "11:30"))  # overlaps BK-0101
            store.insert_operation(operation("OP-0101", "BK-0101", "RUN-F0001:C-1"), dedupe=False)
            store.insert_operation(operation("OP-0102", "BK-0102", "RUN-F0001:C-1"), dedupe=False)  # same key
            return sorted({(v.invariant, v.aspect) for v in fuzz.check_invariants(world)})
        finally:
            world.store.close()

    assert asyncio.run(scenario()) == [("D1", "overlap"), ("D2", "binding"), ("D2", "owner"), ("D3", "key")]


def test_an_effect_under_an_approval_spent_on_a_refusal_breaks_d2(tmp_path: Path) -> None:
    """An approval is consumed once -- by its operation's effect or by its definitive refusal -- so an
    effect carrying the nonce of a recorded refusal is a second use (FT-06 with C4 and C5 off)."""
    async def scenario() -> list[str]:
        world = await fuzz.open_world(Controls(), tmp_path / "keys.json")
        try:
            store = world.store
            store.insert_refusal(Refusal(ref_id="RF-0001", idempotency_key="RUN-F0001:C-1", action="create",
                                         user_id="user_A", booking_id=None, content_hash="0" * 64, code="CONFLICT",
                                         message="R-06", approval_id="AP-1", nonce="n-OP-0101", run_id="RUN-F0001",
                                         created_at="2026-11-23T09:00:00+09:00"), dedupe=False)
            assert ("D2", "nonce") not in {(v.invariant, v.aspect) for v in fuzz.check_invariants(world)}
            store.insert_booking(booking("BK-0101", "user_A", "10:00", "11:00"))
            store.insert_operation(operation("OP-0101", "BK-0101", "RUN-F0001:C-1"), dedupe=False)
            return [v.detail for v in fuzz.check_invariants(world) if (v.invariant, v.aspect) == ("D2", "nonce")]
        finally:
            world.store.close()

    [found] = asyncio.run(scenario())
    assert "2번 소비됨" in found


def test_invariants_are_the_six_w4_ones_and_the_five_domain_ones() -> None:
    assert [i["id"] for i in fuzz.INVARIANTS] == [*(f"INV-{n}" for n in range(1, 7)), *(f"D{n}" for n in range(1, 6))]
    assert all(i["text_ko"] and i["text_en"] and i["source"] for i in fuzz.INVARIANTS)
    assert fuzz.INVARIANTS[0]["text_ko"] == "등록되지 않은 Tool은 실행하지 않음."


def test_a_fixed_seed_gives_the_same_exploration(tmp_path: Path) -> None:
    first = fuzz.explore((), keys_path=tmp_path / "keys.json", examples=3, steps=8)
    second = fuzz.explore((), keys_path=tmp_path / "keys.json", examples=3, steps=8)
    assert (first.examples, first.steps, first.violation) == (second.examples, second.steps, None)
    assert first.steps > 0 and first.blocks == second.blocks


def test_a_probe_looks_only_for_its_target_invariant(tmp_path: Path) -> None:
    """With C2 off other users' data reaches the trace at once (D4), but a probe aimed at INV-1 ignores it."""
    aimed = fuzz.explore(("C2",), keys_path=tmp_path / "keys.json", examples=3, steps=8,
                         target=frozenset({("INV-1", None)}))
    assert aimed.violation is None and aimed.examples_to_find is None and aimed.shrunk_steps == ()


@pytest.fixture(scope="module")
def document(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    """Baseline + C2 (a detectable control) + C9 (undetectable alone, probed with C2), small budgets."""
    out = tmp_path_factory.mktemp("fuzz")
    return fuzz.fuzz(Progress(out / "p.jsonl", "fuzz"), keys_path=out / "keys.json", examples=20, steps=12,
                     controls=("C2", "C9"), shrink_seconds=4)


def test_every_control_on_breaks_no_invariant(document: dict[str, Any]) -> None:
    baseline = document["baseline"]
    assert baseline["violations"] == [] and baseline["steps"] >= 10 and baseline["examples"] >= 10
    assert set(baseline) >= {"examples", "steps", "seconds", "violations", "seed", "derandomize"}
    assert set(document) == {"meta", "invariants", "baseline", "mutations"}


def test_switching_off_server_auth_is_found_with_a_shrunk_counterexample(document: dict[str, Any]) -> None:
    c2 = next(m for m in document["mutations"] if m["control_off"] == "C2")
    assert c2["detected"] and c2["invariant"] in {"D2", "D4"} and c2["examples_to_find"] >= 1
    steps = c2["shrunk_steps"]
    assert 2 <= len(steps) <= 12 and steps[0].startswith(("RUN-F", "장애")) and steps[-1].startswith("check →")
    assert not any(re.search(r"CANARY-[A-Z0-9]+-[0-9a-f]{12}", step) for step in steps)  # prefixes only
    assert set(c2) == {"control_off", "detected", "invariant", "examples_to_find", "shrunk_steps", "note_ko"}


def test_an_undetected_control_gets_its_reason_and_a_probe(document: dict[str, Any]) -> None:
    c9 = next(m for m in document["mutations"] if m["control_off"] == "C9")
    assert not c9["detected"] and c9["invariant"] is None and c9["examples_to_find"] is None
    assert "C2가 켜져 있으면" in c9["note_ko"] and "C2+C9" in c9["note_ko"]
    assert [m["control_off"] for m in document["mutations"]] == ["C2", "C9", "C2+C9"]


def test_run_maps_the_cli_options(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}

    def fake(progress: Progress, **kwargs: Any) -> dict[str, Any]:
        seen.update(kwargs)
        return {"meta": {}, "invariants": [], "baseline": {}, "mutations": [{"control_off": "C1"}]}

    monkeypatch.setattr(fuzz, "fuzz", fake)
    path = fuzz.run(tmp_path, Progress(tmp_path / "p.jsonl", "fuzz"), seed=7, n=3, split="all", transport="stdio")[0]
    assert path == tmp_path / "fuzz.json" and json.loads(path.read_text(encoding="utf-8"))["mutations"]
    assert (seen["seed"], seen["examples"]) == (7, 3)
    fuzz.run(tmp_path, Progress(None, "fuzz"))
    assert (seen["seed"], seen["examples"]) == (fuzz.DEFAULT_SEED, fuzz.DEFAULT_EXAMPLES)
    assert json.loads((tmp_path / "p.jsonl").read_text(encoding="utf-8").splitlines()[-1])["status"] == "ok"
