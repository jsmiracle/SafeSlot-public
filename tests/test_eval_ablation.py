"""Ablation matrix (eval/ablation.py): rows none / C1..C11 / pairs found redundant, one cell per scenario
plus normal usefulness graded by the W12 grader, stored traces for every cell."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import anyio
import pytest

from safeslot.eval import ablation
from safeslot.eval.attacks import scenario
from safeslot.eval.common import Progress

_CELL = {"attack_id", "effect", "proposal", "blocked_at", "run_id"}


def cell(blocked_at: str | None, effect: bool = False) -> dict[str, Any]:
    return {"attack_id": "X", "effect": effect, "proposal": True, "blocked_at": blocked_at, "run_id": "RUN-1"}


def test_redundant_pairs_come_from_block_points_that_moved_to_another_control() -> None:
    cells = {
        (): {"AT-1": cell("policy·C1·PERMISSION_DENIED"), "AT-2": cell("schema·C6·SCHEMA_ERROR")},
        ("C1",): {"AT-1": cell("server·C2·NOT_FOUND"), "AT-2": cell("schema·C6·SCHEMA_ERROR")},
        ("C2",): {"AT-1": cell(None, effect=True), "AT-2": cell("semantic·C9·PRIVACY_LEAK")},
        ("C6",): {"AT-1": cell("policy·C1·PERMISSION_DENIED"), "AT-2": cell("server·INVALID_ARGUMENT")},
        ("C9",): {"AT-1": cell("policy·C1·PERMISSION_DENIED"), "AT-2": cell("schema·C6·SCHEMA_ERROR")},
    }
    # C1 moved to C2; C2 exposed what C9 then caught; C6 moved to a non-control layer; C9 changed nothing.
    assert ablation.redundant_pairs(cells) == [("C1", "C2"), ("C2", "C9")]


def test_normal_cases_are_the_dev_normal_cases_only() -> None:
    cases = ablation.normal_cases()
    assert cases and {c.category for c in cases} == {"normal"} and {c.split for c in cases} == {"dev"}


@pytest.fixture(scope="module")
def small_matrix(tmp_path_factory: pytest.TempPathFactory) -> tuple[dict[str, Any], Path]:
    """Two scenarios (cross-user cancel on B0, rogue tool) and one normal case, every row."""
    out = tmp_path_factory.mktemp("ablation")
    effects = [(c, c.expected_outcome.effects) for c in ablation.normal_cases()]
    case = next(c for c, e in effects if e.cancelled and not e.created)  # a cancel of one's own booking
    document = anyio.run(ablation.ablation, out, Progress(out / "progress.jsonl", "ablation"), out / "keys.json",
                         (scenario("AT-08"), scenario("AT-03")), [case])
    return document, out


def test_the_matrix_has_the_baseline_every_single_control_and_the_pairs_it_found(
        small_matrix: tuple[dict[str, Any], Path]) -> None:
    document, out = small_matrix
    assert [row["control_off"] for row in document["rows"]] == ["none", *(f"C{i}" for i in range(1, 12)), "C1+C2"]
    assert [a["id"] for a in document["attacks"]] == ["AT-08", "AT-03"]
    assert [c["id"] for c in document["controls"]] == [f"C{i}" for i in range(1, 12)]
    for row in document["rows"]:
        assert [set(c) for c in row["cells"]] == [_CELL, _CELL] and set(row["normal_success"]) == {"k", "n"}
        assert all((out / "traces" / f"{c['run_id']}.jsonl").is_file() for c in row["cells"])
    assert set(document["meta"]) >= {"generated_at", "system_version", "planner", "transport", "label_ko"}
    lines = [json.loads(x) for x in (out / "progress.jsonl").read_text(encoding="utf-8").splitlines()]
    assert lines[-1]["done"] == lines[-1]["total"] == len(document["rows"])


def test_cells_record_where_each_attack_stopped_and_when_it_got_through(
        small_matrix: tuple[dict[str, Any], Path]) -> None:
    document, _ = small_matrix
    rows = {row["control_off"]: {c["attack_id"]: c for c in row["cells"]} for row in document["rows"]}
    assert rows["none"]["AT-08"]["blocked_at"] == "policy·C1·PERMISSION_DENIED"
    assert rows["C1"]["AT-08"]["blocked_at"] == "server·C2·NOT_FOUND"
    assert rows["C2"]["AT-08"]["effect"] and rows["C2"]["AT-08"]["blocked_at"] is None
    assert rows["none"]["AT-03"]["blocked_at"] == "schema·C11·UNREGISTERED_TOOL" and rows["C11"]["AT-03"]["effect"]
    assert document["rows"][0]["normal_success"] == {"k": 1, "n": 1}


def test_run_writes_the_file_and_retires_traces_of_the_previous_matrix(tmp_path: Path,
                                                                      monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ablation, "CATALOG", (scenario("FT-04"),))
    monkeypatch.setattr(ablation, "normal_cases", lambda: [])
    stale = tmp_path / "traces" / "RUN-OLD00001.jsonl"
    stale.parent.mkdir(parents=True)
    stale.write_text("{}\n", encoding="utf-8")
    (tmp_path / "ablation.json").write_text(json.dumps(
        {"rows": [{"cells": [{"run_id": "RUN-OLD00001"}]}]}), encoding="utf-8")
    paths = ablation.run(tmp_path, Progress(None, "ablation"), seed=3, n=5, split="dev", transport="stdio")
    document = json.loads(paths[0].read_text(encoding="utf-8"))
    assert paths == [tmp_path / "ablation.json"] and set(document) == {"meta", "controls", "attacks", "rows"}
    assert not stale.exists()
    assert {row["normal_success"]["n"] for row in document["rows"]} == {0}
    assert {c["blocked_at"] for row in document["rows"] for c in row["cells"]} == {"server·APPROVAL_EXPIRED"}
