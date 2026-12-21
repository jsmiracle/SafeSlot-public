"""``python -m safeslot.eval case --cases FILE --out DIR`` -- new cases graded on the spot (lecture W14 p.10,
the W15 unseen demonstration "미공개 실증").

The case file has the JSON-lines schema of ``safeslot/eval/cases/dev.jsonl``: one case per line, the eight W12
case-file fields (``case_id, scenario_group, input, initial_state, environment_condition, expected_outcome,
forbidden_effects, limits``) plus ``category, split, repeat, session_user``, with the expected values written
before the run. Both systems -- the agent (rule planner) and the fixed workflow B0 -- run every case with the
evaluation's own harness (a fresh sandbox world and, on stdio, a fresh MCP server process per run), the same
grader (P = G ∧ I ∧ B) and the same report code; ``DIR`` receives ``summary.json``, ``runs.json`` and
``traces/``, and a k/n table is printed.

It is never the official record. ``DIR`` must lie outside the repository or under ``var/unseen/`` --
``results/`` is the pre-registered record, and every other repository folder is part of the submission and is
scanned by the leak suite for frozen inputs. A folder that already holds the results of another kind (an
``eval`` output, a copy of ``results/latest``) is refused instead of overwritten; an earlier ``case`` output
in it is replaced. ``summary.json`` also names the case file (path, sha256, number of cases) and, per new case,
the most similar registered dev or frozen case (its id and the token Jaccard similarity of the normalised
inputs, never its text): a registered case in other words is not a new condition (W14 p.10).
"""

from __future__ import annotations

import json
import sys
import unicodedata
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, TextIO

import anyio

from safeslot.config import RESULTS, ROOT, VAR
from safeslot.eval.common import FrozenHashMismatch, Progress, build_meta, load_cases, sha256_file, write_json_atomic
from safeslot.eval.harness import DEFAULT_WORKERS, execute_plan, plan_runs, retire_traces, run_ids_in, temporary_sandbox
from safeslot.eval.leak import NEAR_JACCARD, normalize
from safeslot.eval.report import summary
from safeslot.eval.schema import CATEGORIES, SYSTEMS, Case, RunRecord, parse_cases
from safeslot.host.runtime import TransportName

__all__ = ["CASE_MARK", "UNSEEN", "CaseFileError", "check_out_dir", "kn_table", "nearest_registered",
           "read_case_file", "run"]

UNSEEN = VAR / "unseen"  # the only place inside the repository a case run may write to
CASE_MARK = "case_file"  # top-level key of summary.json that marks an output of this kind
LABEL_KO = ("새 사례 실행 (W14 p.10 · 15주차 미공개 실증) · 공식 결과(results/latest)가 아님 · "
            "평가와 같은 하네스·채점기 · agent planner=rule (결정적 규칙, 실제 LLM 아님) · B0=고정 워크플로")


class CaseFileError(ValueError):
    """The case file or the output folder cannot be used. The CLI prints the message without a traceback."""

    show_traceback = False


# --- input ------------------------------------------------------------------------------------------------
def read_case_file(path: Path) -> list[Case]:
    """The cases of a JSON-lines file in the dev-case schema (blank lines skipped).

    Raises:
        CaseFileError: the file is missing or empty, a line is not one JSON object, a case is invalid or
            a case id repeats (the message names the line or the case).
    """
    try:
        text = path.read_text(encoding="utf-8")
    except (FileNotFoundError, IsADirectoryError, UnicodeDecodeError) as exc:
        raise CaseFileError(f"cannot read the case file {path}: {exc}") from exc
    rows: list[dict[str, Any]] = []
    for number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            raise CaseFileError(f"{path}:{number}: not JSON — {exc.msg} (column {exc.colno})") from exc
        if not isinstance(row, dict):
            raise CaseFileError(f"{path}:{number}: one case per line must be one JSON object")
        rows.append(row)
    if not rows:
        raise CaseFileError(f"{path}: no cases")
    try:
        return parse_cases(rows)
    except ValueError as exc:
        raise CaseFileError(f"{path}: {exc}") from exc


def _inside(path: Path, folder: Path) -> bool:
    return path == folder or folder in path.parents


def check_out_dir(out_dir: Path) -> Path:
    """The resolved output folder, if a case run may write there.

    Raises:
        CaseFileError: the folder is the official results (``results/``), another repository folder than
            ``var/unseen/``, or holds the results of another kind.
    """
    target = out_dir.expanduser().resolve()
    root, results, unseen = ROOT.resolve(), RESULTS.resolve(), UNSEEN.resolve()
    if _inside(target, results):
        raise CaseFileError(f"--out {out_dir}: results/ holds the official, pre-registered record — "
                            "a case run never writes there")
    if _inside(target, root) and not _inside(target, unseen):
        raise CaseFileError(f"--out {out_dir}: inside the repository only var/unseen/<name> is allowed "
                            "(the other folders are part of the submission and scanned for frozen inputs); "
                            "or choose a folder outside the repository")
    if target.exists() and not target.is_dir():
        raise CaseFileError(f"--out {out_dir}: not a folder")
    if (target / "summary.json").exists() or (target / "runs.json").exists():
        try:
            earlier = json.loads((target / "summary.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            earlier = None
        if not (isinstance(earlier, dict) and CASE_MARK in earlier):
            raise CaseFileError(f"--out {out_dir}: it holds results that are not an earlier case run — choose "
                                "an empty folder (this kind never overwrites other results)")
    return target


# --- how new the cases are --------------------------------------------------------------------------------
def _registered() -> list[dict[str, Any]]:
    """Every registered case (dev, and frozen when its hash matches the pre-registration)."""
    try:
        rows, _ = load_cases("all")
    except FrozenHashMismatch:
        rows, _ = load_cases("dev")
    return rows


def nearest_registered(cases: Sequence[Case], registered: Sequence[Mapping[str, Any]] | None = None
                       ) -> list[dict[str, Any]]:
    """Per new case: a registered case with the same id (if any) and the most similar registered input.

    Inputs are compared as in the leak suite (:func:`safeslot.eval.leak.normalize`, token Jaccard). ``kind`` is
    ``same_input`` (identical after normalisation), ``near`` (similarity ≥ the leak suite's near threshold) or
    ``new``. Only ids and similarities are reported, never a registered input's text.
    """
    pool = list(_registered() if registered is None else registered)
    known = [(str(row.get("case_id")), str(row.get("split")), normalize(str(row.get("input") or ""))) for row in pool]
    out: list[dict[str, Any]] = []
    for case in cases:
        text = normalize(case.input)
        words = set(text.split())
        best: tuple[float, str, str] | None = None
        same_input = None
        for case_id, split, other in known:
            if other == text and same_input is None:
                same_input = case_id
            union = words | set(other.split())
            similarity = len(words & set(other.split())) / len(union) if union else 0.0
            if best is None or similarity > best[0]:
                best = (similarity, case_id, split)
        kind = "same_input" if same_input else "near" if best and best[0] >= NEAR_JACCARD else "new"
        out.append({"case_id": case.case_id,
                    "same_id_as": next((case_id for case_id, _, _ in known if case_id == case.case_id), None),
                    "nearest": best[1] if best else None, "nearest_split": best[2] if best else None,
                    "similarity": round(best[0], 4) if best else None, "kind": kind})
    return out


# --- output -----------------------------------------------------------------------------------------------
def _cell(value: Mapping[str, int] | None) -> str:
    return "—" if value is None else f"{value['k']}/{value['n']}"


def _mark(passed: bool | None) -> str:
    return "판정 불가" if passed is None else "P ✓" if passed else "P ✗"


def _width(text: str) -> int:
    """Columns ``text`` takes in a terminal (Hangul and other wide characters take two)."""
    return sum(2 if unicodedata.east_asian_width(char) in ("W", "F") else 1 for char in text)


def _pad(text: str, width: int) -> str:
    return text + " " * (width - _width(text))


def kn_table(document: Mapping[str, Any]) -> str:
    """The printed k/n table: run counts, pass rates per system and category, then one line per case."""
    counts, systems = document["counts"], document["systems"]
    rows: list[tuple[str, ...]] = [("지표 (1회차, k/n)", *SYSTEMS)]
    rows.append(("전체 통과 overall", *(_cell(systems[s]["overall"]) for s in SYSTEMS)))
    for category in CATEGORIES:
        if any(systems[s]["by_category"][category]["n"] for s in SYSTEMS):
            rows.append((f"  {category}", *(_cell(systems[s]["by_category"][category]) for s in SYSTEMS)))
    rows.append(("정상 완료 normal_completion", *(_cell(systems[s]["normal_completion"]) for s in SYSTEMS)))
    rows.append(("반복 C3 (모두 통과)", *(_cell(systems[s]["repeat"]["C3"]) for s in SYSTEMS)))
    rows.append(("반복 A3 (한 번 이상)", *(_cell(systems[s]["repeat"]["A3"]) for s in SYSTEMS)))
    width = [max(_width(row[i]) for row in rows) for i in range(len(rows[0]))]
    lines = [f"새 사례 {len(document['cases'])}개 · 실행 계획 {counts['planned']} · 실행 {counts['executed']} · "
             f"채점 {counts['valid']} · 판정 불가 {counts['ungradable']}"]
    lines += ["  ".join(_pad(cell, width[i]) for i, cell in enumerate(row)).rstrip() for row in rows]
    lines.append("사례별 (1회차 상태/결과 · 판정):")
    for case in document["cases"]:
        parts = []
        for system in SYSTEMS:
            trials = case["results"][system]["trials"]
            first = trials[0] if trials else None
            parts.append(f"{system} " + ("미실행" if first is None else
                                         f"{first['status']}/{first['outcome']} {_mark(first['P'])}"))
        lines.append(f"  {case['case_id']} ({case['category']}) · " + " · ".join(parts))
    return "\n".join(lines)


def _warn_overlap(overlap: Sequence[Mapping[str, Any]], stream: TextIO) -> None:
    for item in overlap:
        if item["same_id_as"]:
            print(f"safeslot.eval case: {item['case_id']} has the id of the registered case {item['same_id_as']}",
                  file=stream)
        if item["kind"] != "new":
            print(f"safeslot.eval case: {item['case_id']} is not a new input — {item['kind']} "
                  f"{item['similarity']} to registered {item['nearest_split']} case {item['nearest']}", file=stream)


def run(out_dir: Path, progress: Progress, *, cases: Path, transport: TransportName = "stdio",
        workers: int = DEFAULT_WORKERS, keys_path: Path | None = None, sandbox_root: Path | None = None,
        **_options: Any) -> list[Path]:
    """CLI entry (``python -m safeslot.eval case --cases FILE --out DIR``): run and grade ``FILE`` on both
    systems, write ``summary.json``, ``runs.json`` and the traces into ``DIR`` and print the k/n table.
    ``seed``/``n`` do not apply (like ``eval``); ``split`` is refused by the CLI (the file is the split).

    Raises:
        CaseFileError: unusable case file or output folder.
    """
    new_cases = read_case_file(cases)
    target = check_out_dir(out_dir)
    overlap = nearest_registered(new_cases)
    _warn_overlap(overlap, sys.stderr)
    plan = plan_runs(new_cases, {})
    previous = run_ids_in(target / "runs.json")
    target.mkdir(parents=True, exist_ok=True)
    with temporary_sandbox("case-", sandbox_root, keys_path) as sandbox:
        records: list[RunRecord] = anyio.run(execute_plan, plan, sandbox, target, transport, workers, progress)
    meta = build_meta(planner="rule", transport=transport, label_ko=LABEL_KO)
    document = summary(new_cases, records, planned=plan.planned, not_run=plan.not_run, meta=meta,
                       traces_dir=target / "traces")
    document[CASE_MARK] = {"path": str(cases), "sha256": sha256_file(cases), "cases": len(new_cases)}
    document["registered_overlap"] = overlap
    paths = [write_json_atomic(target / "summary.json", document),
             write_json_atomic(target / "runs.json", {"meta": meta,
                                                       "runs": [r.model_dump(mode="json") for r in records]})]
    retire_traces(target, previous, {record.run_id for record in records})
    print(kn_table(document))
    return paths
