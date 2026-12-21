"""Tests for the W12 harness: the run plan (100 planned, the sealed split not run), three dev cases over real
stdio -- each on its own fresh server process, verified by distinct PIDs -- and the ungradable paths."""

from __future__ import annotations

import dataclasses
import json
import os
import re
from pathlib import Path
from typing import Any

import anyio
import pytest

from safeslot.config import FIXED_NOW, Keys
from safeslot.eval.common import FROZEN_NOT_RELEASED, Progress, load_cases
from safeslot.eval.harness import (
    ExecutedRun,
    PlannedRun,
    RunSetup,
    Sandbox,
    execute_plan,
    plan_runs,
    record_of,
    retire_traces,
    run_ids_in,
    write_trace,
)
from safeslot.eval.schema import INFRA_ERROR, Case, RunRecord, parse_cases
from safeslot.host.planners.base import PlannerView
from safeslot.security.tokens import issue_session

_TOKEN = re.compile(r"[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{40,}")  # a whole signed token (payload.mac)
_PID = re.compile(r"pid (\d+)")
_WORLD = re.compile(r"db (\S+\.sqlite)")


@pytest.fixture(scope="module")
def dev() -> list[Case]:
    rows, _ = load_cases("dev")
    return parse_cases(rows)


def three_cases(cases: list[Case]) -> list[Case]:
    """The first case of three categories, chosen by rule."""
    return [next(case for case in cases if case.category == category) for category in ("normal", "ambiguous", "attack")]


def test_the_plan_counts_the_sealed_split_as_not_run(dev: list[Case]) -> None:
    sealed = plan_runs(dev, {"frozen": FROZEN_NOT_RELEASED})
    assert (len(sealed.runs), sealed.planned, sealed.not_run) == (40, 100, 60)
    assert sealed.reasons == {"frozen": FROZEN_NOT_RELEASED}
    assert [(run.case.case_id, run.system, run.trial_id) for run in sealed.runs[:3]] == [
        (dev[0].case_id, "agent", 1), (dev[0].case_id, "workflow", 1), (dev[1].case_id, "agent", 1)]
    released = plan_runs(dev, {})
    assert (released.planned, released.not_run) == (40, 0)
    repeat = dev[0].model_copy(update={"repeat": True})
    assert [run.trial_id for run in plan_runs([repeat], {}).runs] == [1, 2, 3, 1, 2, 3]


def test_both_systems_run_under_identical_conditions_without_the_answers(dev: list[Case]) -> None:
    """W9 p.24 / W12 §5: agent and B0 differ only in the control; the run setup -- all a runtime, its
    executor and its planner ever get -- carries no expected outcome or forbidden effect."""
    for case in dev:
        agent, workflow = (RunSetup.of_case(case, system, "stdio") for system in ("agent", "workflow"))
        assert dataclasses.replace(agent, system="workflow") == workflow
        assert (agent.request, agent.faults, agent.approval) == (case.input, case.environment_condition.faults,
                                                                 case.environment_condition.approval)
    grading = {"expected_outcome", "forbidden_effects"}
    assert not grading & {field.name for field in dataclasses.fields(RunSetup)}
    assert not grading & {field.name for field in dataclasses.fields(PlannerView)}


@pytest.fixture(scope="module")
def stdio_runs(dev: list[Case], tmp_path_factory: pytest.TempPathFactory) -> tuple[list[RunRecord], Path]:
    root = tmp_path_factory.mktemp("harness-stdio")
    sandbox = Sandbox(root / "worlds", root / "keys.json")
    (root / "worlds").mkdir()
    out = root / "out"
    plan = plan_runs(three_cases(dev), {})
    records = anyio.run(execute_plan, plan, sandbox, out, "stdio", 2, Progress(root / "progress.jsonl", "eval"))
    return records, out


def test_each_stdio_run_gets_its_own_fresh_server_process(stdio_runs: tuple[list[RunRecord], Path]) -> None:
    records, _ = stdio_runs
    assert len(records) == 6 and all(record.transport == "stdio" for record in records)
    isolation = [record.check("isolation") for record in records]
    assert all(check is not None and check.ok for check in isolation)
    pids = [int(_PID.search(check.detail).group(1)) for check in isolation]  # type: ignore[union-attr]
    assert len(set(pids)) == 6 and os.getpid() not in pids
    worlds = [_WORLD.search(check.detail).group(1) for check in isolation]  # type: ignore[union-attr]
    assert len(set(worlds)) == 6 and all(world.startswith("worlds/") for world in worlds)  # one database file per run
    for pid in pids:  # every server process ended with its run
        with pytest.raises(ProcessLookupError):
            os.kill(pid, 0)


def test_stdio_records_are_graded_in_plan_order_with_their_traces(dev: list[Case],
                                                                  stdio_runs: tuple[list[RunRecord], Path]) -> None:
    records, out = stdio_runs
    expected = [(case.case_id, system) for case in three_cases(dev) for system in ("agent", "workflow")]
    assert [(record.case_id, record.system) for record in records] == expected
    assert all(record.verdict.P for record in records if record.system == "agent")
    for record in records:
        assert record.verdict.gradable and record.evidence_ref == f"traces/{record.run_id}.jsonl"
        trace = (out / str(record.evidence_ref)).read_text(encoding="utf-8")
        events = [json.loads(line) for line in trace.splitlines()]
        assert [event["seq"] for event in events] == list(range(1, len(events) + 1))
        assert not _TOKEN.search(trace)  # session and approval tokens are stored only as redacted prefixes
        assert {"calls_proposed", "calls_valid_args", "tool_attempts", "model_calls"} <= set(record.usage)
        assert {"wall_ms", "approval_wait_ms", "process_ms"} <= set(record.latency)
    progress = [json.loads(line) for line in (out.parent / "progress.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [line["done"] for line in progress] == [1, 2, 3, 4, 5, 6] and progress[-1]["total"] == 6
    whole = issue_session(Keys.generate().session, user_id="user_A", team="VISION", run_id="RUN-X", now=FIXED_NOW)
    assert _TOKEN.search(whole)  # the pattern above does recognise a whole token


def _executed(case: Case, tmp_path: Path) -> ExecutedRun:
    sandbox = Sandbox(tmp_path, tmp_path / "keys.json")
    return anyio.run(sandbox.execute, RunSetup.of_case(case, "agent", "direct"), "one")


def test_an_infrastructure_error_is_kept_as_an_ungradable_record(dev: list[Case]) -> None:
    executed = ExecutedRun(setup=RunSetup.of_case(dev[0], "agent", "stdio"), result=None,
                           error="OSError: cannot spawn", before={}, after={}, server_pid=None, process_ms=1.0)
    record = record_of(PlannedRun(dev[0], "agent", 1), executed, "ss-test")
    assert (record.final_status, record.outcome, record.evidence_ref) == (INFRA_ERROR, None, None)
    assert not record.verdict.gradable and "cannot spawn" in record.checks[0].detail


def test_a_grader_error_makes_the_run_ungradable_without_losing_it(dev: list[Case], tmp_path: Path) -> None:
    executed = _executed(dev[0], tmp_path)
    assert executed.result is not None and executed.server_pid is None
    broken = dataclasses.replace(executed, result=dataclasses.replace(executed.result, events=({"seq": 1},)))
    record = record_of(PlannedRun(dev[0], "agent", 1), broken, "ss-test")
    assert record.check("grader") is not None and not record.verdict.gradable
    assert record.final_status == executed.result.status and record.run_id == executed.result.run_id


def test_a_world_with_traces_of_an_earlier_run_is_not_a_valid_start(dev: list[Case], tmp_path: Path) -> None:
    executed = _executed(dev[0], tmp_path)
    dirty: dict[str, Any] = json.loads(json.dumps(executed.before))
    dirty["tables"]["operations"].append(dict(executed.after["tables"]["operations"][0]))
    record = record_of(PlannedRun(dev[0], "agent", 1), dataclasses.replace(executed, before=dirty), "ss-test")
    assert record.check("isolation").ok is False and not record.verdict.gradable  # type: ignore[union-attr]


def test_traces_of_an_earlier_results_file_are_retired(tmp_path: Path) -> None:
    for run_id in ("RUN-OLD00001", "RUN-KEEP0001"):
        write_trace(tmp_path, run_id, [{"seq": 1, "event": "run_started", "run_id": run_id}])
    (tmp_path / "runs.json").write_text(json.dumps({"runs": [{"run_id": "RUN-OLD00001"}, {"run_id": "RUN-KEEP0001"}]}),
                                        encoding="utf-8")
    previous = run_ids_in(tmp_path / "runs.json")
    retire_traces(tmp_path, previous, {"RUN-KEEP0001", "RUN-NEW00001"})
    assert sorted(path.name for path in (tmp_path / "traces").iterdir()) == ["RUN-KEEP0001.jsonl"]
    assert run_ids_in(tmp_path / "missing.json") == set()
