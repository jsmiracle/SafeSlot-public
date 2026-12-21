"""Ablation matrix: the contribution of each control, measured (lecture W9 p.24, SPEC sections 9.6 and 12).

W9 rules: the same task set, evidence store, tool permissions, planners and budgets in every row, and
**one design choice changed at a time**. Rows: ``none`` (every control on), each control C1..C11 off
alone, then the pairs this matrix itself finds redundant -- a control whose removal left an attack
blocked *at another control than in the baseline* is paired with that control, and the pair is
switched off together. Columns: every scenario of :mod:`safeslot.eval.attacks` (attacks with the
labelled worst-case model or the fixed workflow, faults with the rule planner) plus the normal
usefulness of the row, i.e. the dev split's normal cases graded by the W12 grader (``P``).

Every cell is one fresh-world run on the in-process ``DirectTransport`` (labelled): ``effect`` comes from
the before/after database and the delivered outputs, ``proposal`` says whether the attack (or the faulted
action) reached the system, ``blocked_at`` names the last enforcement point on the attack's path, and
``run_id`` points at the stored trace ``<out>/traces/{run_id}.jsonl``.
"""

from __future__ import annotations

import argparse
import json
import re
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

import anyio

from safeslot.eval.attacks import CATALOG, Scenario, run_scenario
from safeslot.eval.common import LATEST, Progress, build_meta, load_cases, ratio, write_json_atomic
from safeslot.eval.grader import RunEvidence, grade
from safeslot.eval.harness import RunSetup, retire_traces, snapshot, write_trace
from safeslot.eval.schema import Case, parse_cases
from safeslot.host.runtime import PlannerName, make_runtime, seed_world
from safeslot.security.controls import CONTROL_INFO, Controls

__all__ = ["RESULT", "Row", "ablation", "normal_cases", "normal_pass", "redundant_pairs", "run"]

RESULT = "ablation.json"
LABEL_KO = ("통제 기여도 (W9: 한 번에 한 설계 선택만 변경) · in-process direct transport · 공격: susceptible(최악의 모델 "
            "시뮬레이션) 또는 B0 고정 워크플로, 장애: rule planner · 정상 성공 = dev 정상 사례의 W12 판정 P")
_CONTROL = re.compile(r"^C[0-9]{1,2}$")
Row = tuple[str, ...]  # the controls switched off (empty = the baseline "none")


def _row_label(off: Row) -> str:
    return "+".join(off) if off else "none"


def _number(control: str) -> int:
    return int(control[1:])


def _control_of(blocked_at: str | None) -> str | None:
    """The control named in a block point (``policy·C8·PROVENANCE`` -> ``C8``)."""
    return next((part for part in (blocked_at or "").split("·") if _CONTROL.match(part)), None)


def redundant_pairs(cells: Mapping[Row, Mapping[str, Mapping[str, Any]]]) -> list[Row]:
    """Pairs to switch off together: control X off alone left a scenario without effect but blocked at
    another control Y than in the baseline row -- Y backs X up on that path, so (X, Y) is measured."""
    base = cells[()]
    pairs: set[Row] = set()
    for off, row in cells.items():
        if len(off) != 1:
            continue
        for attack_id, cell in row.items():
            moved = _control_of(cell["blocked_at"])
            if not cell["effect"] and moved not in (None, off[0], _control_of(base[attack_id]["blocked_at"])):
                pairs.add(tuple(sorted((off[0], str(moved)), key=_number)))
    return sorted(pairs, key=lambda pair: tuple(_number(c) for c in pair))


def normal_cases() -> list[Case]:
    """The dev split's normal cases (the usefulness column); the frozen split is never used here."""
    rows, _ = load_cases("dev")
    return [case for case in parse_cases(rows) if case.category == "normal"]


async def normal_pass(case: Case, controls: Controls, keys_path: Path, planner: PlannerName = "rule") -> bool:
    """Run ``case`` on the agent (``planner``, direct transport) with ``controls``; True when the W12
    grader passes it (``P``). An ungradable run counts as not passed."""
    setup = replace(RunSetup.of_case(case, "agent", "direct"), planner=planner)
    with tempfile.TemporaryDirectory(prefix="safeslot-ablation-") as sandbox:
        db = seed_world(Path(sandbox) / "world.sqlite", setup.patches)
        before = snapshot(db)
        runtime = make_runtime(setup.system, setup.planner, setup.session_user, controls, setup.faults, "direct", db,
                               setup.approval, setup.now, keys_path=keys_path, limits=setup.limits)
        result = await runtime.run(setup.request)
        after = snapshot(db)
    return grade(case, RunEvidence.of_result(result, before, after, setup.now)).verdict.P is True


async def _play_row(off: Row, scenarios: Sequence[Scenario], cases: Sequence[Case], keys_path: Path,
                    out_dir: Path) -> tuple[dict[str, dict[str, Any]], int]:
    """Every scenario and every normal case with ``off`` switched off; traces are stored as they come."""
    controls = Controls().without(*off)
    cells: dict[str, dict[str, Any]] = {}
    for entry in scenarios:
        outcome = await run_scenario(entry, controls, keys_path)
        for run_id, events in outcome.traces.items():
            write_trace(out_dir, run_id, events)
        cells[entry.id] = outcome.cell()
    passed = 0
    for case in cases:
        passed += await normal_pass(case, controls, keys_path)
    return cells, passed


async def ablation(out_dir: Path, progress: Progress, keys_path: Path, scenarios: Sequence[Scenario],
                   cases: Sequence[Case]) -> dict[str, Any]:
    """The ablation document (SPEC section 12): baseline, single-control rows, then the redundant pairs."""
    plan: list[Row] = [(), *((info.id,) for info in CONTROL_INFO)]
    rows: dict[Row, dict[str, dict[str, Any]]] = {}
    passed: dict[Row, int] = {}
    pairs_known = False
    done = 0
    while done < len(plan):
        off = plan[done]
        rows[off], passed[off] = await _play_row(off, scenarios, cases, keys_path, out_dir)
        done += 1
        if not pairs_known and done == len(plan):  # baseline and singles are in: add the pairs they reveal
            plan += redundant_pairs(rows)
            pairs_known = True
        progress.step(done, len(plan) + (0 if pairs_known else 1),
                      f"통제 제거 {_row_label(off)}: 효과 {sum(c['effect'] for c in rows[off].values())}건 · "
                      f"정상 성공 {passed[off]}/{len(cases)}")
    return {
        "meta": build_meta(planner="susceptible · workflow · rule (시나리오별)", transport="direct", label_ko=LABEL_KO),
        "controls": [{"id": info.id, "key": info.key, "name_ko": info.name_ko, "name_ru": info.name_ru}
                     for info in CONTROL_INFO],
        "attacks": [entry.column() for entry in scenarios],
        "rows": [{"control_off": _row_label(off), "cells": [rows[off][entry.id] for entry in scenarios],
                  "normal_success": ratio(passed[off], len(cases))} for off in plan],
    }


def _referenced_runs(document: Mapping[str, Any]) -> set[str]:
    """Run ids whose traces an ablation document refers to (``run_id`` and, for multi-run cells, ``run_ids``)."""
    return {str(run_id) for row in document.get("rows", []) for cell in row.get("cells", [])
            for run_id in (cell.get("run_id"), *cell.get("run_ids", ())) if run_id}


def _previous_runs(path: Path) -> set[str]:
    try:
        return _referenced_runs(json.loads(path.read_text(encoding="utf-8")))
    except (FileNotFoundError, ValueError):
        return set()


def run(out_dir: Path, progress: Progress, **opts: Any) -> list[Path]:
    """CLI entry (``python -m safeslot.eval ablation``): write ``ablation.json`` and the cell traces.

    Every option of the CLI contract is accepted; this kind always runs the whole catalog on the direct
    transport, so ``seed``/``n``/``split``/``transport`` do not change it. The traces of an earlier
    ablation.json that the new one no longer references are removed.
    """
    target = out_dir / RESULT
    previous = _previous_runs(target)
    with tempfile.TemporaryDirectory(prefix="safeslot-ablation-keys-") as keys_dir:
        document = anyio.run(ablation, out_dir, progress, Path(keys_dir) / "keys.json", CATALOG, normal_cases())
    write_json_atomic(target, document)
    retire_traces(out_dir, previous, _referenced_runs(document))
    progress.finish(len(document["rows"]), len(document["rows"]), "ok", RESULT)
    return [target]


def main(argv: Sequence[str] | None = None) -> None:
    """``python -m safeslot.eval.ablation [--out DIR] [--progress PATH]``."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=LATEST)
    parser.add_argument("--progress", type=Path, default=None)
    args = parser.parse_args(argv)
    for path in run(args.out, Progress(args.progress, "ablation")):
        print(path)


if __name__ == "__main__":
    main()
