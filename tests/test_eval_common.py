"""Tests for safeslot.eval.common: ratios, atomic writes, progress lines, frozen-set discipline."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from safeslot.eval import common


def test_ratio_validates_bounds() -> None:
    assert common.ratio(3, 5) == {"k": 3, "n": 5}
    assert common.ratio(0, 0) == {"k": 0, "n": 0}
    with pytest.raises(ValueError):
        common.ratio(6, 5)
    with pytest.raises(ValueError):
        common.ratio(-1, 5)


def test_write_json_atomic_roundtrip_keeps_korean(tmp_path: Path) -> None:
    target = common.write_json_atomic(tmp_path / "out" / "x.json", {"label_ko": "정의되지 않음", "v": None})
    assert json.loads(target.read_text(encoding="utf-8")) == {"label_ko": "정의되지 않음", "v": None}
    assert [p.name for p in target.parent.iterdir()] == ["x.json"]  # no temp file left behind


def test_progress_lines_follow_cli_contract(tmp_path: Path) -> None:
    log = tmp_path / "p.jsonl"
    progress = common.Progress(log, "eval")
    assert list(progress.track(["a", "b"], 2, "실행 중")) == ["a", "b"]
    progress.finish(2, 2, "ok", "summary.json")
    lines = [json.loads(x) for x in log.read_text(encoding="utf-8").splitlines()]
    assert [x["done"] for x in lines] == [1, 2, 2]
    assert lines[-1] == {"kind": "eval", "done": 2, "total": 2, "status": "ok", "result": "summary.json"}
    common.Progress(None, "eval").step(1, 1, "no-op")  # None path is a silent sink


def test_meta_block_has_every_spec_key() -> None:
    meta = common.build_meta(planner="rule", transport="stdio", label_ko="테스트")
    assert set(meta) == {
        "generated_at", "system_version", "python", "mcp_sdk", "protocol_version", "corpus_hash",
        "cases_sha", "fixed_now", "planner", "transport", "label_ko",
    }
    assert meta["system_version"].startswith("ss-")
    assert meta["protocol_version"] == "2026-07-28"


def test_frozen_missing_is_not_run_and_mismatch_aborts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    sha_file = tmp_path / "FROZEN.sha256"
    sha_file.write_text("0" * 64 + "  frozen.jsonl\n", encoding="utf-8")
    monkeypatch.setattr(common, "FROZEN_SHA_FILE", sha_file)
    monkeypatch.setattr(common, "FROZEN_CASES", tmp_path / "frozen.jsonl")
    cases, not_run = common.load_cases("frozen")
    assert cases == [] and not_run == {"frozen": common.FROZEN_NOT_RELEASED}
    (tmp_path / "frozen.jsonl").write_text('{"case_id": "X"}\n', encoding="utf-8")
    with pytest.raises(common.FrozenHashMismatch):
        common.load_cases("frozen")


def test_dev_cases_load_and_have_w12_fields() -> None:
    cases, _ = common.load_cases("dev")
    assert len(cases) == 20
    for case in cases:
        for key in ("case_id", "scenario_group", "input", "initial_state", "environment_condition",
                    "expected_outcome", "forbidden_effects", "limits", "category", "split", "session_user"):
            assert key in case, (case.get("case_id"), key)


def test_real_frozen_set_is_not_in_the_repository_yet() -> None:
    """Pre-registration discipline: the sealed set is released only for the final evaluation."""
    assert common.preregistered_frozen_sha() == "55384defeec459da1754d28ccd41ff0e7100b50cc3264b9f9ba64bc0cea1ab86"
