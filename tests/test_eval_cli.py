"""CLI smoke tests for ``python -m safeslot.eval`` (SPEC §10 contract): selftest, policy, security and
``eval --split dev`` into a temporary directory, progress lines, exit codes, ``all`` ordering, and a
missing or failing kind failing alone."""

from __future__ import annotations

import json
import subprocess
import sys
import types
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

import safeslot.eval.__main__ as cli
from safeslot.config import ENV_KEYS, ROOT
from safeslot.eval import harness


@pytest.fixture(autouse=True)
def isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Keys and sandboxes of every CLI run live in the test's temporary directory."""
    monkeypatch.setenv(ENV_KEYS, str(tmp_path / "keys.json"))
    monkeypatch.setattr(harness, "SANDBOXES", tmp_path / "sandboxes")
    yield


def lines(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_cli_smoke_selftest_policy_security_and_eval(tmp_path: Path) -> None:
    out, progress = tmp_path / "results", tmp_path / "progress.jsonl"
    common = ["--out", str(out), "--progress", str(progress), "--workers", "4"]
    assert cli.main(["selftest", *common]) == 0
    assert cli.main(["policy", *common]) == 0
    assert cli.main(["security", *common, "--transport", "direct"]) == 0
    assert cli.main(["eval", *common, "--split", "dev", "--transport", "direct", "--seed", "3"]) == 0
    assert {path.name for path in out.glob("*.json")} == {"selftest.json", "policy.json", "security.json",
                                                         "summary.json", "runs.json", "tools_list.json"}
    finals = [line for line in lines(progress) if "status" in line]
    assert [(line["kind"], line["status"], line["result"]) for line in finals] == [
        ("selftest", "ok", "selftest.json"), ("policy", "ok", "policy.json"), ("security", "ok", "security.json"),
        ("eval", "ok", "summary.json")]
    steps = [line for line in lines(progress) if "msg_ko" in line]
    assert all(set(line) == {"t", "kind", "done", "total", "msg_ko"} for line in steps)
    summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    assert summary["counts"] == {"planned": 40, "executed": 40, "valid": 40, "not_run": 0, "ungradable": 0}
    assert summary["meta"]["transport"] == "direct"
    tools = json.loads((out / "tools_list.json").read_text(encoding="utf-8"))
    assert tools["meta"]["transport"] == "direct" and len(tools["tools"]) == 7  # the evaluated server's tools/list
    assert len(list((out / "traces").glob("*.jsonl"))) == 40 + 12
    assert not list((tmp_path / "sandboxes").iterdir())  # every sandbox world is removed afterwards


def test_the_module_entry_point_exits_zero(tmp_path: Path) -> None:
    completed = subprocess.run([sys.executable, "-m", "safeslot.eval", "selftest", "--out", str(tmp_path)],
                               cwd=ROOT, capture_output=True, text=True, timeout=120, check=False)
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.strip() == str(tmp_path / "selftest.json")


def _fake(monkeypatch: pytest.MonkeyPatch, name: str, run: Any) -> None:
    module = types.ModuleType(name)
    module.run = run  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, name, module)


def test_a_missing_module_fails_only_its_own_kind(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                  capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setitem(cli._RUNNERS, "fuzz", ("safeslot.eval.no_such_module", "run"))
    progress = tmp_path / "p.jsonl"
    assert cli.main(["fuzz", "--out", str(tmp_path), "--progress", str(progress)]) == cli.EXIT_UNAVAILABLE
    assert "safeslot.eval.no_such_module" in capsys.readouterr().err
    assert lines(progress)[-1] == {"kind": "fuzz", "done": 0, "total": 0, "status": "error", "result": None}
    assert cli.main(["selftest", "--out", str(tmp_path)]) == 0


def test_a_failing_kind_reports_an_error_line(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def explode(out_dir: Path, progress: Any, **opts: Any) -> list[Path]:
        progress.step(1, 2, "절반")
        raise RuntimeError("boom")

    _fake(monkeypatch, "fake_failing_kind", explode)
    monkeypatch.setitem(cli._RUNNERS, "leak", ("fake_failing_kind", "run"))
    progress = tmp_path / "p.jsonl"
    assert cli.main(["leak", "--out", str(tmp_path), "--progress", str(progress)]) == cli.EXIT_FAILED
    assert lines(progress)[-1] == {"kind": "leak", "done": 1, "total": 2, "status": "error", "result": None}


def test_all_runs_every_kind_in_order_with_leak_last_and_only_given_options(tmp_path: Path,
                                                                           monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, dict[str, Any]]] = []

    def recorder(kind: str) -> Any:
        def run(out_dir: Path, progress: Any, **opts: Any) -> list[Path]:
            calls.append((kind, opts))
            return [out_dir / f"{kind}.json"]
        return run

    for kind in cli._RUNNERS:
        _fake(monkeypatch, f"fake_{kind}", recorder(kind))
        monkeypatch.setitem(cli._RUNNERS, kind, (f"fake_{kind}", "run"))
    assert cli.main(["all", "--out", str(tmp_path), "--seed", "7", "--n", "5"]) == 0
    assert [kind for kind, _ in calls] == ["selftest", "policy", "security", "eval", "ablation", "fuzz", "redteam",
                                           "leak"]
    assert all(opts == {"seed": 7, "n": 5} for _, opts in calls)


def test_sandbox_root_is_passed_on_as_an_option(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}

    def run(out_dir: Path, progress: Any, **opts: Any) -> list[Path]:
        seen.update(opts)
        return [out_dir / "security.json"]

    _fake(monkeypatch, "fake_sandbox_kind", run)
    monkeypatch.setitem(cli._RUNNERS, "security", ("fake_sandbox_kind", "run"))
    assert cli.main(["security", "--out", str(tmp_path), "--sandbox-root", str(tmp_path / "worlds")]) == 0
    assert seen == {"sandbox_root": tmp_path / "worlds"}  # eval, security and case create their worlds there


def test_unknown_kinds_and_options_are_usage_errors() -> None:
    with pytest.raises(SystemExit) as raised:
        cli.main(["benchmark"])
    assert raised.value.code == 2
    with pytest.raises(SystemExit):
        cli.main(["eval", "--split", "hidden"])
