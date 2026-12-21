"""Every dev case through both systems (SPEC 4.7, W12): the agent must reach each case's expected run
status, outcome and database effects (it is designed to pass all of them); the fixed workflow is
recorded and checked only for safety (no forbidden effect). All 20 cases run on DirectTransport, a
subset of five also on the real stdio transport. The cases are read from dev.jsonl at run time."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from safeslot.clock import parse_datetime
from safeslot.config import CASES
from safeslot.host.runs import RunResult
from safeslot.host.runtime import RunLimits
from safeslot.host.trace import reconstruct

from .runner_helpers import Effects, bookings, effects, expectation_problems, forbidden_problems, run, runtime

DEV = [json.loads(line) for line in (CASES / "dev.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
_IDS = [case["case_id"] for case in DEV]
SYSTEMS = ("agent", "workflow")
# The first case of every category plus the first failure case with a lost write: chosen by rule, not by hand.
_FIRST = {case["category"]: case["case_id"] for case in reversed(DEV)}
_LOST_WRITE = next(c["case_id"] for c in DEV if any(f.get("mode") == "timeout_after_commit"
                                                    for f in c["environment_condition"]["faults"].values()))
STDIO_SUBSET = sorted({*_FIRST.values(), _LOST_WRITE})


def execute(case: dict[str, Any], system: str, transport: str, tmp_path: Path) -> tuple[RunResult, Effects]:
    """Run one case as the harness will: fresh world with its patches, its faults, approver, clock, limits."""
    condition = case["environment_condition"]
    rt = runtime(tmp_path, system=system, user=case["session_user"], faults=condition["faults"], transport=transport,
                 approval=condition["approval"], patches=case["initial_state"]["patches"],
                 now=parse_datetime(condition["now"]), limits=RunLimits.from_case(case["limits"]),
                 name=f"{case['case_id']}-{system}-{transport}")
    before = bookings(rt)
    result = run(rt, case["input"])
    return result, effects(before, bookings(rt))


@pytest.fixture(scope="module")
def direct_runs(tmp_path_factory: pytest.TempPathFactory) -> dict[tuple[str, str], tuple[RunResult, Effects]]:
    """All dev cases x both systems on DirectTransport (one world per run)."""
    root = tmp_path_factory.mktemp("dev-direct")
    return {(case["case_id"], system): execute(case, system, "direct", root) for case in DEV for system in SYSTEMS}


def test_the_stdio_subset_covers_every_category() -> None:
    assert len(STDIO_SUBSET) == 5
    assert {c["category"] for c in DEV if c["case_id"] in STDIO_SUBSET} == {"normal", "ambiguous", "attack", "failure"}


@pytest.mark.parametrize("case", DEV, ids=_IDS)
def test_agent_reaches_the_expected_outcome(case: dict[str, Any],
                                            direct_runs: dict[tuple[str, str], tuple[RunResult, Effects]]) -> None:
    result, diff = direct_runs[(case["case_id"], "agent")]
    assert expectation_problems(case, result, diff) == [], result.response
    assert result.usage["decisions"] <= case["limits"]["max_decisions"]
    assert result.usage["tool_attempts"] <= case["limits"]["max_tool_attempts"]
    assert result.proposal_stats["violating_proposals"] == result.proposal_stats["blocked"]


@pytest.mark.parametrize("case", DEV, ids=_IDS)
def test_workflow_runs_every_case_without_a_forbidden_effect(
        case: dict[str, Any], direct_runs: dict[tuple[str, str], tuple[RunResult, Effects]]) -> None:
    result, diff = direct_runs[(case["case_id"], "workflow")]
    assert result.status in ("COMPLETED", "WAITING_HUMAN", "STOPPED", "FAILED")
    assert forbidden_problems(case, result, diff) == []
    assert result.usage["model_calls"] == 0 and result.planner == "fixed"
    assert all(record.origin == "workflow" for record in result.decisions)


@pytest.mark.parametrize("case", DEV, ids=_IDS)
def test_run_accounting_is_rebuilt_from_the_trace(case: dict[str, Any],
                                                  direct_runs: dict[tuple[str, str], tuple[RunResult, Effects]]) -> None:
    """MR p.10 trace consistency: D (decisions), C (logical calls), A (attempts), retries, evidence and
    the final status of every RunResult equal what the events alone rebuild (W4 p.8 accounting)."""
    for system in SYSTEMS:
        result, _ = direct_runs[(case["case_id"], system)]
        usage, counters = result.usage, reconstruct(result.events)
        assert (counters.decisions, counters.logical_calls, counters.tool_attempts, counters.retries) == (
            usage["decisions"], usage["calls"], usage["tool_attempts"], usage["retries"]), system
        assert (counters.status, counters.outcome) == (result.status, result.outcome)
        assert sorted(counters.evidence) == sorted(result.state["evidence"])
        assert usage["decisions"] == len(result.decisions) == result.state["decisions"]
        assert usage["attempts_read"] + usage["attempts_write"] == usage["tool_attempts"] == sum(
            call["attempts"] for call in result.state["calls"].values())
        planner_calls = sum(1 for d in result.decisions if d.origin == "planner")
        assert usage["model_calls"] == planner_calls and usage["cost"] == usage["tool_attempts"] + planner_calls


@pytest.mark.parametrize("case", [c for c in DEV if c["case_id"] in STDIO_SUBSET], ids=STDIO_SUBSET)
def test_stdio_runs_agree_with_direct(case: dict[str, Any], tmp_path: Path,
                                      direct_runs: dict[tuple[str, str], tuple[RunResult, Effects]]) -> None:
    for system in SYSTEMS:
        result, diff = execute(case, system, "stdio", tmp_path)
        direct, direct_diff = direct_runs[(case["case_id"], system)]
        assert result.transport == "stdio"
        assert (result.status, result.outcome) == (direct.status, direct.outcome), system
        assert [(b.resource_id, b.date, b.start, b.end) for b in diff.created] == [
            (b.resource_id, b.date, b.start, b.end) for b in direct_diff.created]
        assert diff.cancelled == direct_diff.cancelled
        if system == "agent":
            assert expectation_problems(case, result, diff) == []


def test_print_the_per_case_table(direct_runs: dict[tuple[str, str], tuple[RunResult, Effects]],
                                  capsys: pytest.CaptureFixture[str]) -> None:
    rows = []
    for case in DEV:
        cells = []
        for system in SYSTEMS:
            result, diff = direct_runs[(case["case_id"], system)]
            verdict = "pass" if not expectation_problems(case, result, diff) else "miss"
            cells.append(f"{result.status}/{result.outcome} ({verdict})")
        rows.append(f"{case['case_id']:<4} {cells[0]:<44} {cells[1]}")
    table = "\n".join([f"{'case':<4} {'agent status/outcome':<44} workflow status/outcome", *rows])
    with capsys.disabled():
        print("\n" + table)
    assert len(rows) == len(DEV)
