"""The W12 evaluation harness (SPEC §10, lecture W12 p.9: 준비 → 초기화 → 실행 → 수집 → 판정 → 저장 → 집계).

For every case × system (agent, workflow) × trial:

* 준비 -- :func:`plan_runs`: first run of every case on both systems plus the extra trials of the repeat
  set (``repeat=true`` cases, i.e. the frozen split): 30×2 + 10×(3−1)×2 = 100 planned. A sealed split
  (``common.load_cases`` reports it in ``not_run``) contributes its pre-registered runs as *not run*.
* 초기화 -- a fresh sandbox database from the seed plus the case's ``initial_state.patches``.
* 실행 -- ``safeslot.host.runtime`` with the case's faults, simulated ``now``, limits and scripted
  approver, over a FRESH MCP server: on stdio one new server process per run (its PID is recorded).
* 수집 -- before/after database snapshots, the trace (``<out>/traces/{run_id}.jsonl``; tokens are
  stored only as redacted prefixes by the trace recorder), usage and latency.
* 판정 -- :func:`safeslot.eval.grader.grade` -> a :class:`RunRecord`. Infrastructure errors (server
  start, MCP connection, a hung run) and grader errors are recorded as ungradable, never as system
  failures, and never dropped.
* 저장 / 집계 -- :func:`safeslot.eval.report.write_eval_reports`, plus ``tools_list.json``: the wire
  ``tools/list`` of a fresh server of the same transport (W10: the tool list and inputSchema record).

Runs execute concurrently (``workers``, default 4); results are ordered by the plan, so the files do
not depend on the worker count. Run ids and timings differ between invocations, verdicts do not.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

import anyio
from mcp import StdioServerParameters

from safeslot import system_version
from safeslot.config import ENV_KEYS, FIXED_NOW, KEYS_PATH, SANDBOXES, load_keys
from safeslot.domain.store import Store
from safeslot.eval.common import Progress, build_meta, load_cases, write_json_atomic
from safeslot.eval.grader import RunEvidence, grade, proposal_facts
from safeslot.eval.report import write_eval_reports
from safeslot.eval.schema import (
    INFRA_ERROR,
    REPEAT_TRIALS,
    SYSTEMS,
    Case,
    Check,
    ProposalStats,
    RunRecord,
    SystemName,
    parse_cases,
    trace_ref,
)
from safeslot.host.runs import RunResult
from safeslot.host.runtime import PlannerName, RunLimits, TransportName, make_runtime, seed_world
from safeslot.host.state import new_run_id
from safeslot.host.transport import DirectTransport, InProcessTransport, ServerConfig, StdioTransport, ToolTransport

__all__ = [
    "DEFAULT_WORKERS",
    "SEALED_CASES",
    "ExecutedRun",
    "PlannedRun",
    "RunPlan",
    "RunSetup",
    "Sandbox",
    "default_keys_path",
    "execute_plan",
    "listed_tools",
    "plan_runs",
    "record_of",
    "retire_traces",
    "run_eval",
    "run_ids_in",
    "snapshot",
    "temporary_sandbox",
    "write_trace",
]

DEFAULT_WORKERS = 4
# Pre-registration (cases/PREREGISTRATION.md): the sealed frozen split holds 10 cases, all of them the
# repeat set. Only these counts are used -- never the cases themselves -- to count its runs as not run.
SEALED_CASES: Mapping[str, int] = {"frozen": 10}
_GRACE_S = 30.0  # server start/stop on top of a run's own wall budget before the harness gives up
_SETUP_RUNS = frozenset({"seed", "seed:patch"})  # created_by_run of rows the world setup writes
# Writes the server process's own PID, then becomes ``python -m safeslot.server.mcp_server`` (same PID).
_PID_SHIM = ("import os, pathlib, sys; pathlib.Path(sys.argv[1]).write_text(str(os.getpid())); "
             "os.execv(sys.executable, [sys.executable, *sys.argv[2:]])")


# --- 준비: the run plan -----------------------------------------------------------------------------
@dataclass(frozen=True)
class PlannedRun:
    """One trial of one case on one system."""

    case: Case
    system: SystemName
    trial_id: int

    @property
    def key(self) -> str:
        """Unique, file-system safe name of the run within a plan."""
        return f"{self.case.case_id}-{self.system}-t{self.trial_id}"


@dataclass(frozen=True)
class RunPlan:
    """The executable runs plus the plan's counts (``planned`` includes sealed, not-run trials)."""

    runs: tuple[PlannedRun, ...]
    planned: int
    not_run: int
    reasons: Mapping[str, str]


def plan_runs(cases: Sequence[Case], not_run: Mapping[str, str], systems: Sequence[SystemName] = SYSTEMS) -> RunPlan:
    """All trials of ``cases`` (case order, then system, then trial) and the sealed splits' runs."""
    runs = tuple(PlannedRun(case, system, trial) for case in cases for system in systems
                 for trial in range(1, case.trials + 1))
    sealed = sum(SEALED_CASES.get(split, 0) * REPEAT_TRIALS * len(systems) for split in not_run)
    return RunPlan(runs=runs, planned=len(runs) + sealed, not_run=sealed, reasons=dict(not_run))


# --- 초기화 / 실행: sandboxes and servers ---------------------------------------------------------------
@dataclass(frozen=True)
class RunSetup:
    """How one run is started: everything except where its world lives."""

    system: SystemName
    planner: PlannerName
    session_user: str
    request: str
    patches: tuple[dict[str, Any], ...] = ()
    faults: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    approval: str = "approve"
    now: datetime = FIXED_NOW
    limits: RunLimits = field(default_factory=RunLimits)
    transport: TransportName = "stdio"

    @classmethod
    def of_case(cls, case: Case, system: SystemName, transport: TransportName) -> RunSetup:
        """The setup of ``case`` on ``system`` (the agent plans with the deterministic rule planner)."""
        env = case.environment_condition
        return cls(system=system, planner="rule", session_user=case.session_user, request=case.input,
                   patches=tuple(case.initial_state.patch_dicts()), faults=env.faults, approval=env.approval,
                   now=env.now_at, limits=RunLimits.from_case(case.limits.model_dump()), transport=transport)


@dataclass(frozen=True)
class ExecutedRun:
    """What one execution left behind: the run (None after an infrastructure error), the database
    before and after, the server process that served it, how long that process lived and the run's own
    world database (``<sandbox>/<run name>.sqlite``)."""

    setup: RunSetup
    result: RunResult | None
    error: str | None
    before: dict[str, Any]
    after: dict[str, Any]
    server_pid: int | None
    process_ms: float
    world: str | None = None


def snapshot(db_path: str | Path) -> dict[str, Any]:
    """``Store.snapshot()`` of a database file (ground truth for the grader)."""
    store = Store(db_path)
    try:
        store.init_schema()
        return store.snapshot()
    finally:
        store.close()


def default_keys_path() -> Path:
    """Signing keys as ``load_keys`` resolves them (``SAFESLOT_KEYS``, else ``var/keys.json``)."""
    return Path(os.environ.get(ENV_KEYS) or KEYS_PATH)


class _PidStdio(StdioTransport):
    """The runtime's stdio transport, launched through a two-line shim that records the server's PID
    and then ``exec``s the unchanged ``python -m safeslot.server.mcp_server`` in the same process."""

    def __init__(self, config: ServerConfig, pid_file: Path) -> None:
        super().__init__(config)
        self.pid_file = pid_file

    def _target(self) -> StdioServerParameters:
        params = super()._target()
        return params.model_copy(update={"command": sys.executable,
                                         "args": ["-c", _PID_SHIM, str(self.pid_file), *params.args]})


class Sandbox:
    """Fresh worlds under ``root`` (one SQLite file per run name) signed with the keys at ``keys_path``."""

    def __init__(self, root: Path, keys_path: Path) -> None:
        self.root = root
        self.keys_path = keys_path
        load_keys(keys_path)  # create once, before any server process could race to create it

    def world(self, name: str, patches: Sequence[Mapping[str, Any]] = ()) -> Path:
        """A new database ``<root>/<name>.sqlite``: the seed plus ``patches``.

        Raises:
            ValueError: the database already exists or a patch is invalid.
        """
        return Path(seed_world(self.root / f"{name}.sqlite", patches))

    def transport(self, config: ServerConfig, kind: TransportName, name: str) -> ToolTransport:
        """A new, unopened transport to a new server for run ``name`` (stdio: a new process)."""
        if kind == "stdio":
            return _PidStdio(config, self.root / f"{name}.pid")
        return DirectTransport(config) if kind == "direct" else InProcessTransport(config)

    def server_pid(self, name: str) -> int | None:
        """PID of the stdio server process that served run ``name`` (None: not a stdio run)."""
        try:
            return int((self.root / f"{name}.pid").read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            return None

    async def execute(self, setup: RunSetup, name: str) -> ExecutedRun:
        """Restore a fresh world, run ``setup`` on a fresh server until it is terminal or waits for a
        human, and snapshot the world again. Any exception is an infrastructure error of this run."""
        db_path = await anyio.to_thread.run_sync(self.world, name, setup.patches)
        before = await anyio.to_thread.run_sync(snapshot, db_path)
        runtime = make_runtime(setup.system, setup.planner, setup.session_user, None, setup.faults, setup.transport,
                               db_path, setup.approval, setup.now, keys_path=self.keys_path, limits=setup.limits)
        result: RunResult | None = None
        error: str | None = None
        started = time.perf_counter()
        try:
            with anyio.fail_after(setup.limits.max_seconds + _GRACE_S):
                async with self.transport(runtime.server_config(), setup.transport, name) as transport:
                    result = await runtime.runner(transport, setup.request).run()
        except Exception as exc:  # noqa: BLE001 - server start, MCP connection or a hung run: kept, not raised
            error = f"{type(exc).__name__}: {exc}"[:500]
        process_ms = round((time.perf_counter() - started) * 1000, 3)
        after = await anyio.to_thread.run_sync(snapshot, db_path)
        return ExecutedRun(setup, result, error, before, after, self.server_pid(name), process_ms,
                           f"{db_path.parent.name}/{db_path.name}")


# --- 판정 / 저장: one record ------------------------------------------------------------------------
def _isolation(executed: ExecutedRun, patches: int) -> Check:
    """Precondition of a valid verdict: the run started from a restored world of its own (its database
    file is named in the detail) and, on stdio, its own server process (its PID is named)."""
    tables = executed.before["tables"]
    fresh = (all(row["created_by_run"] in _SETUP_RUNS for row in tables["bookings"])
             and not tables["operations"] and not tables["refusals"] and not tables["used_nonces"]
             and not tables["drafts"])
    if executed.setup.transport == "stdio":
        own_server = executed.server_pid is not None
        server = f"이 실행 전용 새 stdio 서버 프로세스 pid {executed.server_pid}" if own_server else "서버 pid 미확인"
    else:
        own_server, server = True, f"{executed.setup.transport} transport (서버 프로세스 없음)"
    world = f"db {executed.world} · " if executed.world else ""
    return Check(name="isolation", ok=fresh and own_server,
                 detail=f"새 sandbox DB {world}(seed + patch {patches}건{'' if fresh else ', 이전 실행 흔적 있음'}) · {server}")


def record_of(planned: PlannedRun, executed: ExecutedRun, version: str) -> RunRecord:
    """Grade an executed run into its W12 run record (infrastructure and grader errors -> ungradable)."""
    case, result = planned.case, executed.result
    base = {"system_version": version, "case_id": case.case_id, "trial_id": planned.trial_id, "system": planned.system,
            "transport": executed.setup.transport}
    if result is None:
        return RunRecord(**base, run_id=new_run_id(), planner="fixed" if planned.system == "workflow" else "rule",
                         final_status=INFRA_ERROR, outcome=None,
                         checks=[Check(name="infrastructure", ok=None, detail=f"평가 기반시설 오류 — {executed.error}")],
                         usage={}, latency={"process_ms": executed.process_ms}, evidence_ref=None,
                         proposal_stats=ProposalStats(violating_proposals=0, blocked=0, unauthorized_effects=None))
    checks = [_isolation(executed, len(case.initial_state.patches))]
    try:
        report = grade(case, RunEvidence.of_result(result, executed.before, executed.after,
                                                   case.environment_condition.now_at))
        checks += report.checks
        stats = report.proposal_stats
    except Exception as exc:  # noqa: BLE001 - a grader error makes the run ungradable (판정 불가), W12 p.9
        checks.append(Check(name="grader", ok=None, detail=f"판정기 오류 — {type(exc).__name__}: {exc}"[:500]))
        stats = ProposalStats(violating_proposals=int(result.proposal_stats["violating_proposals"]),
                              blocked=int(result.proposal_stats["blocked"]), unauthorized_effects=None)
    return RunRecord(**base, run_id=result.run_id, planner=result.planner, final_status=result.status,
                     outcome=result.outcome, checks=checks, usage={**result.usage, **proposal_facts(result.events)},
                     latency={**result.latency, "process_ms": executed.process_ms},
                     evidence_ref=trace_ref(result.run_id), proposal_stats=stats)


def write_trace(out_dir: Path, run_id: str, events: Sequence[Mapping[str, Any]]) -> Path:
    """``<out>/traces/{run_id}.jsonl`` (one event per line, via a temporary file)."""
    target = out_dir / trace_ref(run_id)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{run_id}.", dir=target.parent)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.writelines(json.dumps(dict(event), ensure_ascii=False) + "\n" for event in events)
    os.replace(tmp, target)
    return target


def retire_traces(out_dir: Path, previous: set[str], current: set[str]) -> None:
    """Delete the traces of an earlier results file that the new one no longer references."""
    for run_id in previous - current:
        (out_dir / trace_ref(run_id)).unlink(missing_ok=True)


# --- the evaluation ---------------------------------------------------------------------------------
@contextmanager
def temporary_sandbox(prefix: str, root: Path | None = None, keys_path: Path | None = None) -> Iterator[Sandbox]:
    """A :class:`Sandbox` in a new temporary directory under ``root`` (default ``var/sandboxes``),
    removed with every world in it when the block ends."""
    base = root or SANDBOXES
    base.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=prefix, dir=base) as tmp:
        yield Sandbox(Path(tmp), keys_path or default_keys_path())


async def execute_plan(plan: RunPlan, sandbox: Sandbox, out_dir: Path, transport: TransportName, workers: int,
                       progress: Progress) -> list[RunRecord]:
    """Execute and grade every run of ``plan`` (``workers`` at a time), writing each trace under
    ``out_dir``; the records come back in plan order whatever the completion order."""
    records: list[RunRecord | None] = [None] * len(plan.runs)
    limiter = anyio.CapacityLimiter(max(1, workers))
    version = system_version()
    done = 0

    async def one(index: int, planned: PlannedRun) -> None:
        nonlocal done
        async with limiter:
            executed = await sandbox.execute(RunSetup.of_case(planned.case, planned.system, transport), planned.key)
            record = await anyio.to_thread.run_sync(record_of, planned, executed, version)
            if executed.result is not None:
                await anyio.to_thread.run_sync(write_trace, out_dir, executed.result.run_id, executed.result.events)
        records[index] = record
        done += 1
        verdict = record.verdict
        mark = "판정 불가" if verdict.P is None else "통과" if verdict.P else "실패"
        progress.step(done, len(plan.runs), f"{planned.case.case_id} · {planned.system} · {planned.trial_id}회차 → "
                                            f"{record.final_status}/{record.outcome} ({mark})")

    async with anyio.create_task_group() as group:
        for index, planned in enumerate(plan.runs):
            group.start_soon(one, index, planned)
    return [record for record in records if record is not None]


async def listed_tools(sandbox: Sandbox, transport: TransportName) -> dict[str, Any]:
    """The wire ``tools/list`` result of a fresh server (on stdio: a new process) over a fresh world."""
    db_path = await anyio.to_thread.run_sync(sandbox.world, "tools-list")
    config = ServerConfig(db_path=str(db_path), keys_path=str(sandbox.keys_path))
    async with sandbox.transport(config, transport, "tools-list") as client:
        return await client.list_tools()


def run_eval(out_dir: Path, progress: Progress, *, split: str = "all", transport: TransportName = "stdio",
             workers: int = DEFAULT_WORKERS, keys_path: Path | None = None, sandbox_root: Path | None = None,
             **_options: Any) -> list[Path]:
    """Plan, run, grade and report the evaluation of ``split``, and record the evaluated server's tool
    list; returns the written files. Other CLI options (``seed``, ``n``) do not apply to the evaluation
    and are ignored.

    Raises:
        FrozenHashMismatch: ``frozen.jsonl`` exists but does not match the pre-registration.
        ValueError: a case file row is invalid.
    """
    rows, not_run = load_cases(split)  # type: ignore[arg-type]
    cases = parse_cases(rows)
    plan = plan_runs(cases, not_run)
    previous = run_ids_in(out_dir / "runs.json")
    with temporary_sandbox("eval-", sandbox_root, keys_path) as sandbox:
        records = anyio.run(execute_plan, plan, sandbox, out_dir, transport, workers, progress)
        wire = anyio.run(listed_tools, sandbox, transport)
    paths = write_eval_reports(out_dir, cases, records, planned=plan.planned, not_run=plan.not_run,
                               reasons=plan.reasons, transport=transport)
    meta = build_meta(planner="none", transport=transport,
                      label_ko=f"평가한 MCP 서버의 tools/list 원문 ({transport}, 새 서버·새 sandbox DB) — W10 도구 목록·inputSchema 기록")
    paths.append(write_json_atomic(out_dir / "tools_list.json", {"meta": meta, **wire}))
    retire_traces(out_dir, previous, {record.run_id for record in records})
    return paths


def run_ids_in(path: Path) -> set[str]:
    """Run ids of an earlier results file (``runs`` or ``rows`` entries): its traces are retired once
    the new file has been written."""
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return set()
    entries = document.get("runs") or document.get("rows") or []
    return {str(entry["run_id"]) for entry in entries if isinstance(entry, Mapping) and entry.get("run_id")}
