"""Tests for the 17 direct policy-call tests (5 allow + 12 deny, W11 lab split): the file shape, every
expectation met, all six W11 principles covered, and a disabled control turning its row red."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from safeslot.eval import policy_tests
from safeslot.eval.common import Progress
from safeslot.security.controls import Controls

PRINCIPLES = {"객체별 인가", "완전 중재", "신뢰 경계", "승인 결박", "정보 흐름", "시간과 현재 상태"}
ROW_KEYS = ["test_id", "principle", "kind", "description_ko", "expected", "actual", "ok", "layer", "code"]


def _run(tmp_path: Path) -> dict[str, Any]:
    [path] = policy_tests.run(tmp_path, Progress(None, "policy"))
    return json.loads(path.read_text(encoding="utf-8"))


def test_five_allow_and_twelve_deny_calls_all_match(tmp_path: Path) -> None:
    document = _run(tmp_path)
    assert list(document) == ["meta", "label_ko", "rows", "allow", "deny", "total"]
    assert document["label_ko"] == "직접 정책 호출 (오프라인) — 실제 MCP 통신·LLM 문서 주입·동시성은 미포함"
    assert (document["allow"], document["deny"], document["total"]) == (
        {"k": 5, "n": 5}, {"k": 12, "n": 12}, {"k": 17, "n": 17})
    rows = document["rows"]
    assert all(list(row) == ROW_KEYS and row["ok"] for row in rows)
    assert {row["principle"] for row in rows} == PRINCIPLES
    assert {row["principle"] for row in rows if row["kind"] == "deny"} == PRINCIPLES
    assert all(row["actual"] == "DENY" and row["code"] for row in rows if row["kind"] == "deny")
    assert all(row["actual"] in ("EXECUTE", "PENDING_APPROVAL") for row in rows if row["kind"] == "allow")
    assert {row["layer"] for row in rows} >= {"schema", "policy", "semantic", "server"}


def test_switching_off_host_object_authorization_turns_its_row_red(tmp_path: Path,
                                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(policy_tests, "Controls", lambda: Controls().without("C1"))
    rows = {row["test_id"]: row for row in _run(tmp_path)["rows"]}
    assert rows["PT-D1"]["ok"] is False and rows["PT-D1"]["actual"] == "PENDING_APPROVAL"
    assert rows["PT-D2"]["ok"] is True  # the server's own check (C2) still refuses the raw call
