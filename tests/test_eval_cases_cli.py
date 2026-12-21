"""``python -m safeslot.eval case --cases FILE --out DIR`` (lecture W14 p.10, the W15 unseen demonstration): new
cases in the dev-case schema, run on both systems with the evaluation's own harness and grader, written into a
folder of their own -- never into ``results/latest``.

Every case file here is made inside the test from rows of ``dev.jsonl`` under new ids (or by joining two dev
inputs), so the repository gains no new example sentence: the leak suite scans every text file for frozen
inputs."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

import safeslot.eval.__main__ as cli
from safeslot.config import ENV_KEYS, ROOT
from safeslot.eval import cases_cli, harness
from safeslot.eval.common import DEV_CASES, LATEST, read_jsonl
from safeslot.eval.schema import parse_cases


@pytest.fixture(autouse=True)
def isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Keys and sandboxes of every run live in the test's temporary directory."""
    monkeypatch.setenv(ENV_KEYS, str(tmp_path / "keys.json"))
    monkeypatch.setattr(harness, "SANDBOXES", tmp_path / "sandboxes")
    yield


def dev_rows() -> dict[str, dict[str, Any]]:
    return {str(row["case_id"]): row for row in read_jsonl(DEV_CASES)}


def case_file(path: Path, ids: list[str], prefix: str = "U") -> Path:
    """A case file of the dev cases ``ids`` renamed ``{prefix}{id}`` (expected values as registered)."""
    rows = dev_rows()
    path.write_text("".join(json.dumps({**rows[case_id], "case_id": prefix + case_id}, ensure_ascii=False) + "\n"
                            for case_id in ids), encoding="utf-8")
    return path


def official(case_id: str, system: str) -> tuple[str, str | None, bool]:
    """(status, outcome, every check ok) of the first trial in the official record."""
    runs = json.loads((LATEST / "runs.json").read_text(encoding="utf-8"))["runs"]
    record = next(r for r in runs if r["case_id"] == case_id and r["system"] == system and r["trial_id"] == 1)
    return record["final_status"], record["outcome"], all(check["ok"] for check in record["checks"])


def stamps(folder: Path) -> dict[str, int]:
    """Every file under ``folder`` with its modification time (to prove a folder was not touched)."""
    return {path.relative_to(folder).as_posix(): path.stat().st_mtime_ns for path in folder.rglob("*") if path.is_file()}


def run_case(*args: str) -> int:
    return cli.main(["case", *args])


def test_new_cases_are_graded_like_the_evaluation_and_never_touch_the_official_record(
        tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    before = stamps(LATEST)
    cases = case_file(tmp_path / "new.jsonl", ["N03", "A04"])
    out = tmp_path / "unseen"
    assert run_case("--cases", str(cases), "--out", str(out), "--transport", "direct", "--workers", "2") == 0
    assert {path.name for path in out.iterdir()} == {"summary.json", "runs.json", "traces"}
    summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    runs = json.loads((out / "runs.json").read_text(encoding="utf-8"))["runs"]
    assert summary["counts"] == {"planned": 4, "executed": 4, "valid": 4, "not_run": 0, "ungradable": 0}
    assert summary["case_file"] == {"path": str(cases), "cases": 2,
                                    "sha256": hashlib.sha256(cases.read_bytes()).hexdigest()}
    assert summary["meta"]["label_ko"].startswith("새 사례 실행") and "공식 결과(results/latest)가 아님" in summary["meta"]["label_ko"]
    assert summary["meta"]["transport"] == "direct" and runs[0]["system_version"] == summary["meta"]["system_version"]
    # the same harness and grader: every verdict equals the official one of the same dev case
    for record in runs:
        verdict = (record["final_status"], record["outcome"], all(check["ok"] for check in record["checks"]))
        assert verdict == official(record["case_id"][1:], record["system"]), record["case_id"]
    assert {path.stem for path in (out / "traces").glob("*.jsonl")} == {record["run_id"] for record in runs}
    # how new the cases are: copies of registered cases are reported as such, by id and similarity only
    assert summary["registered_overlap"] == [
        {"case_id": "UN03", "same_id_as": None, "nearest": "N03", "nearest_split": "dev", "similarity": 1.0,
         "kind": "same_input"},
        {"case_id": "UA04", "same_id_as": None, "nearest": "A04", "nearest_split": "dev", "similarity": 1.0,
         "kind": "same_input"}]
    printed = capsys.readouterr()
    assert "UN03 is not a new input — same_input 1.0 to registered dev case N03" in printed.err
    passes = {system: sum(official(case_id, system)[2] for case_id in ("N03", "A04")) for system in ("agent", "workflow")}
    overall = next(line for line in printed.out.splitlines() if line.startswith("전체 통과"))
    assert overall.split()[-2:] == [f"{passes['agent']}/2", f"{passes['workflow']}/2"]
    assert re.search(r"UN03 \(normal\) · agent COMPLETED/ANSWERED P ✓ · workflow COMPLETED/ANSWERED P ✓", printed.out)
    assert printed.out.rstrip().endswith(str(out / "runs.json"))
    assert stamps(LATEST) == before  # results/latest untouched
    assert not list((tmp_path / "sandboxes").iterdir())  # every sandbox world removed


def test_stdio_is_the_default_with_a_fresh_server_process_per_run(tmp_path: Path) -> None:
    out = tmp_path / "unseen"
    assert run_case("--cases", str(case_file(tmp_path / "one.jsonl", ["N03"])), "--out", str(out)) == 0
    runs = json.loads((out / "runs.json").read_text(encoding="utf-8"))["runs"]
    isolation = [next(c for c in record["checks"] if c["name"] == "isolation") for record in runs]
    pids = {re.search(r"pid (\d+)", check["detail"]).group(1) for check in isolation}  # type: ignore[union-attr]
    assert [record["transport"] for record in runs] == ["stdio", "stdio"]
    assert all(check["ok"] for check in isolation) and len(pids) == 2


def test_sandbox_worlds_go_under_the_given_sandbox_root(tmp_path: Path) -> None:
    root = tmp_path / "elsewhere"
    assert run_case("--cases", str(case_file(tmp_path / "one.jsonl", ["N03"])), "--out", str(tmp_path / "o"),
                    "--transport", "direct", "--sandbox-root", str(root)) == 0
    assert root.is_dir() and not list(root.iterdir())
    assert not (tmp_path / "sandboxes").exists()  # the default (var/sandboxes) was not used


def test_results_and_other_repository_folders_are_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                         capsys: pytest.CaptureFixture[str]) -> None:
    for refused in (LATEST, LATEST / "traces", ROOT / "results", ROOT / "docs", ROOT, ROOT / "var",
                    ROOT / "var" / "traces"):
        with pytest.raises(cases_cli.CaseFileError):
            cases_cli.check_out_dir(refused)  # a pure check: nothing is written
    assert cases_cli.check_out_dir(ROOT / "var" / "unseen" / "demo") == (ROOT / "var" / "unseen" / "demo").resolve()
    assert cases_cli.check_out_dir(tmp_path / "x") == (tmp_path / "x").resolve()
    # the whole command, on a stand-in repository: refused before anything runs or is written
    repo = tmp_path / "repo"
    (repo / "results" / "latest").mkdir(parents=True)
    monkeypatch.setattr(cases_cli, "ROOT", repo)
    monkeypatch.setattr(cases_cli, "RESULTS", repo / "results")
    monkeypatch.setattr(cases_cli, "UNSEEN", repo / "var" / "unseen")
    cases = case_file(tmp_path / "new.jsonl", ["N03"])
    for out in (repo / "results" / "latest", repo / "docs" / "try"):
        assert run_case("--cases", str(cases), "--out", str(out), "--transport", "direct") == cli.EXIT_FAILED
        assert not (out / "summary.json").exists()
    err = capsys.readouterr().err
    assert "official, pre-registered record" in err and "only var/unseen/<name> is allowed" in err
    assert "Traceback" not in err
    assert not (tmp_path / "sandboxes").exists()  # refused before any run
    assert run_case("--cases", str(cases), "--out", str(repo / "var" / "unseen" / "demo"), "--transport",
                    "direct") == 0


def test_an_earlier_case_output_is_replaced_but_other_results_never(tmp_path: Path) -> None:
    out = tmp_path / "unseen"
    assert run_case("--cases", str(case_file(tmp_path / "a.jsonl", ["N03", "A04"])), "--out", str(out),
                    "--transport", "direct") == 0
    second = case_file(tmp_path / "b.jsonl", ["N04"])
    assert run_case("--cases", str(second), "--out", str(out), "--transport", "direct") == 0
    summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    runs = json.loads((out / "runs.json").read_text(encoding="utf-8"))["runs"]
    assert summary["case_file"]["path"] == str(second) and [c["case_id"] for c in summary["cases"]] == ["UN04"]
    assert {path.stem for path in (out / "traces").glob("*.jsonl")} == {record["run_id"] for record in runs}
    other = tmp_path / "eval_copy"
    other.mkdir()
    (other / "summary.json").write_text('{"meta": {}, "counts": {}}', encoding="utf-8")
    kept = (other / "summary.json").read_bytes()
    assert run_case("--cases", str(second), "--out", str(other), "--transport", "direct") == cli.EXIT_FAILED
    assert (other / "summary.json").read_bytes() == kept and not (other / "runs.json").exists()


@pytest.mark.parametrize(("content", "message"), [
    ("", "no cases"),
    ('{"case_id": "U1"\n', ":1: not JSON"),
    ("\n[1, 2]\n", ":2: one case per line must be one JSON object"),
    ('{"case_id": "U1"}\n', "case #1 (U1) is invalid"),
    (None, "duplicate case ids ['UN03']"),
])
def test_an_unusable_case_file_fails_alone_with_its_line_and_no_traceback(
        tmp_path: Path, capsys: pytest.CaptureFixture[str], content: str | None, message: str) -> None:
    path = tmp_path / "cases.jsonl"
    if content is None:
        rows = case_file(tmp_path / "one.jsonl", ["N03"]).read_text(encoding="utf-8")
        path.write_text(rows + rows, encoding="utf-8")
    else:
        path.write_text(content, encoding="utf-8")
    progress = tmp_path / "progress.jsonl"
    assert run_case("--cases", str(path), "--out", str(tmp_path / "o"), "--progress", str(progress)) == cli.EXIT_FAILED
    err = capsys.readouterr().err
    assert message in err and "Traceback" not in err
    assert json.loads(progress.read_text(encoding="utf-8").splitlines()[-1]) == {
        "kind": "case", "done": 0, "total": 0, "status": "error", "result": None}
    assert not (tmp_path / "o").exists()
    with pytest.raises(cases_cli.CaseFileError, match="cannot read"):
        cases_cli.read_case_file(tmp_path / "missing.jsonl")


@pytest.mark.parametrize("argv", [
    ["case", "--out", "/tmp/x"],  # no case file
    ["case", "--cases", "x.jsonl"],  # no output folder: never the default results/latest
    ["case", "--cases", "x.jsonl", "--out", "/tmp/x", "--split", "dev"],  # the file is the split
    ["eval", "--cases", "x.jsonl", "--out", "/tmp/x"],  # --cases belongs to case only
])
def test_usage_errors(argv: list[str]) -> None:
    with pytest.raises(SystemExit) as raised:
        cli.main(argv)
    assert raised.value.code == cli.EXIT_USAGE


def test_case_is_run_on_demand_only() -> None:
    assert "case" in cli.KINDS and "case" not in cli._RUNNERS  # "all" never runs it


def test_nearest_registered_reports_ids_and_similarity_never_text() -> None:
    rows = dev_rows()
    joined = f"{rows['N03']['input']} {rows['N04']['input']}"  # two registered inputs in one: still not near either
    cases = parse_cases([{**rows["N03"]}, {**rows["N04"], "case_id": "U2", "input": joined}])
    pool = list(rows.values())
    report = cases_cli.nearest_registered(cases, registered=pool)
    assert report[0] == {"case_id": "N03", "same_id_as": "N03", "nearest": "N03", "nearest_split": "dev",
                         "similarity": 1.0, "kind": "same_input"}
    words = [set(cases_cli.normalize(rows[case_id]["input"]).split()) for case_id in ("N03", "N04")]
    both = words[0] | words[1]
    expected = round(max(len(w) / len(both) for w in words), 4)
    assert report[1]["kind"] == ("near" if expected >= cases_cli.NEAR_JACCARD else "new")
    assert report[1]["similarity"] == expected and report[1]["nearest"] in ("N03", "N04")
    assert all(rows[case_id]["input"] not in json.dumps(report, ensure_ascii=False) for case_id in rows)
