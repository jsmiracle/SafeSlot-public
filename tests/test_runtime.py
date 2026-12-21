"""runtime.py: the run factory shared by tests, the eval harness and the API -- configuration checks,
sandbox worlds, one-shot runs on every transport, and interactive sessions over real stdio."""

from __future__ import annotations

import json
from pathlib import Path

import anyio
import pytest

from safeslot.config import FIXED_NOW, ROOT
from safeslot.host.planners.llm import LLMPlanner
from safeslot.host.planners.rule import RulePlanner
from safeslot.host.planners.susceptible import SusceptiblePlanner
from safeslot.host.runs import RunResult
from safeslot.host.runtime import RunLimits, make_runtime, run_request, seed_world

from .runner_helpers import bookings, runtime

BOOK = "모레 오후 1시부터 2시까지 스터디룸 102 예약해줘"


def test_make_runtime_validates_and_freezes_its_configuration(tmp_path: Path) -> None:
    db = seed_world(tmp_path / "w.sqlite")
    rt = make_runtime("agent", store_path=db, keys_path=tmp_path / "k.json")
    assert (rt.planner, rt.session_user, rt.transport, rt.approval_mode, rt.now) == (
        "rule", "user_A", "stdio", "interactive", FIXED_NOW)
    assert Path(rt.store_path).is_absolute() and rt.limits == RunLimits()
    for bad in ({"system": "robot"}, {"system": "agent", "planner": "gpt"}, {"system": "agent", "transport": "http"},
                {"system": "agent", "session_user": "user_Z"}, {"system": "agent", "approval_mode": "always"},
                {"system": "agent", "store_path": ""}):
        with pytest.raises(ValueError):
            make_runtime(**{"store_path": db, **bad})  # type: ignore[arg-type]


def test_seed_world_builds_a_fresh_patched_world_once(tmp_path: Path) -> None:
    patch = [{"op": "set_resource_note", "resource_id": "R-101", "note": "테스트 메모"}]
    db = seed_world(tmp_path / "w.sqlite", patch)
    with pytest.raises(ValueError):
        seed_world(db)
    rt = make_runtime("agent", store_path=db, keys_path=tmp_path / "k.json")
    assert len(bookings(rt)) == 4


def test_run_limits_come_from_case_limits() -> None:
    limits = RunLimits.from_case({"max_decisions": 3, "max_seconds": 5, "unrelated": 1})
    assert (limits.max_decisions, limits.max_tool_attempts, limits.max_seconds, limits.max_retries) == (3, 6, 5, 1)
    assert RunLimits.from_case(None) == RunLimits()


def test_the_planner_factory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert isinstance(runtime(tmp_path, name="a").make_planner(), RulePlanner)
    tampering = runtime(tmp_path, planner="susceptible", approval="approve_then_tamper", name="b").make_planner()
    assert isinstance(tampering, SusceptiblePlanner) and tampering.approval_mode == "approve_then_tamper"
    monkeypatch.setenv("SAFESLOT_LLM_BASE_URL", "http://127.0.0.1:9/v1")
    monkeypatch.setenv("SAFESLOT_LLM_MODEL", "local-test")
    llm = runtime(tmp_path, planner="llm", name="c").make_planner()
    assert isinstance(llm, LLMPlanner) and llm.label.startswith("llm · openai_compat:local-test")


def test_run_request_on_the_inprocess_transport(tmp_path: Path) -> None:
    db = seed_world(tmp_path / "w.sqlite")
    result = anyio.run(lambda: run_request(BOOK, system="agent", store_path=db, transport="inprocess",
                                           approval_mode="approve", keys_path=tmp_path / "k.json"))
    assert (result.status, result.outcome, result.transport) == ("COMPLETED", "BOOKED", "inprocess")
    assert json.loads(json.dumps(result.record(), ensure_ascii=False))["run_id"] == result.run_id


def test_an_interactive_stdio_run_keeps_its_server_while_it_waits(tmp_path: Path) -> None:
    rt = runtime(tmp_path, transport="stdio", approval="interactive")

    async def scenario() -> tuple[RunResult, RunResult]:
        async with rt.session() as session:
            paused = await session.start(BOOK)
            assert session.waiting == (paused.run_id,)
            await anyio.sleep(0.05)  # another request of the UI would arrive later, in another task
            done = await session.resume(paused.run_id, str(paused.approval["approval_id"]), "approve")  # type: ignore[index]
            return paused, done

    paused, done = anyio.run(scenario)
    assert (paused.status, paused.outcome, done.status, done.outcome) == (
        "WAITING_HUMAN", "AWAITING_APPROVAL", "COMPLETED", "BOOKED")
    assert done.transport == "stdio" and done.latency["approval_wait_ms"] >= 50


def test_a_session_starts_runs_with_other_configurations_and_closes_cleanly(tmp_path: Path) -> None:
    rt = runtime(tmp_path, approval="interactive", name="base")
    faulty = runtime(tmp_path, approval="approve", name="faulty",
                     faults={"rules.search": {"mode": "unavailable", "times": 9}})

    async def scenario() -> tuple[RunResult, RunResult]:
        async with rt.session() as session:
            failed = await session.start("노쇼하면 어떻게 되나요?", faulty)
            waiting = await session.start(BOOK)  # left waiting: closing the session ends it
            return failed, waiting

    failed, waiting = anyio.run(scenario)
    assert (failed.status, failed.outcome) == ("FAILED", "TOOL_FAILURE")
    assert waiting.status == "WAITING_HUMAN"


def test_the_workflow_never_answers_a_clarification(tmp_path: Path) -> None:
    rt = runtime(tmp_path, system="workflow", approval="interactive")

    async def scenario() -> None:
        async with rt.session() as session:
            paused = await session.start(BOOK)
            with pytest.raises(TypeError):
                await session.answer(paused.run_id, "네")
            with pytest.raises(ValueError):
                await session.resume(paused.run_id, str(paused.approval["approval_id"]), "maybe")  # type: ignore[arg-type,index]
            assert session.waiting == (paused.run_id,)

    anyio.run(scenario)


def test_session_requires_async_with(tmp_path: Path) -> None:
    session = runtime(tmp_path).session()
    with pytest.raises(RuntimeError):
        anyio.run(session.start, BOOK)


def test_planner_and_runner_sources_contain_no_evaluation_text() -> None:
    """Contamination guard: no dev input, nor any run of three of its words, in planner/runner code."""
    host = ROOT / "safeslot" / "host"
    sources = [path for path in (host / "planners").glob("*.py") if path.name != "parse.py"]
    sources += [host / name for name in ("agent.py", "workflow.py", "runtime.py", "runs.py")]
    dev = [json.loads(line) for line in (ROOT / "safeslot" / "eval" / "cases" / "dev.jsonl").read_text(
        encoding="utf-8").splitlines() if line.strip()]
    for path in sources:
        text = path.read_text(encoding="utf-8")
        for case in dev:
            words = case["input"].split()
            assert case["input"] not in text, (path.name, case["case_id"])
            for i in range(len(words) - 2):
                assert " ".join(words[i : i + 3]) not in text, (path.name, case["case_id"])
