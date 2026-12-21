"""Runtime factory: the one place that wires a run (SPEC section 4.7 ``make_runtime``), shared by
tests, the eval harness and the API.

* :func:`make_runtime` -> :class:`Runtime`, a frozen configuration: system (agent | workflow),
  planner (rule | susceptible | llm), session user, controls, faults, transport (stdio | inprocess |
  direct), world database, approval mode, simulated ``now`` and run limits.
* :meth:`Runtime.run` -- one run on a fresh transport (evaluation: one stdio server process per run
  over its own sandbox database). The transport closes when the call returns, paused or not.
* :meth:`Runtime.session` -- interactive runs for the UI: each run keeps its transport open inside
  its own task while it waits for a human, so :meth:`RuntimeSession.resume` (approval) and
  :meth:`RuntimeSession.answer` (clarification) may arrive later, from other tasks.
* :func:`run_request` is ``make_runtime(...).run(request)``; :func:`seed_world` creates a sandbox
  database (seed world + ``initial_state`` patches).

The session principal and its team come from the synthetic user directory, never from the request.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from types import TracebackType
from typing import Any, Literal, Self

import anyio
from anyio.abc import TaskGroup
from anyio.streams.memory import MemoryObjectReceiveStream, MemoryObjectSendStream

from safeslot.clock import Clock
from safeslot.config import FIXED_NOW, KEYS_PATH, load_keys
from safeslot.domain.seed import build_seed
from safeslot.domain.store import Store
from safeslot.host.agent import AgentRunner
from safeslot.host.approvals import APPROVER_MODES, ApproverMode
from safeslot.host.executor import Executor
from safeslot.host.planners.base import Planner
from safeslot.host.planners.parse import parse_request
from safeslot.host.planners.rule import RulePlanner
from safeslot.host.planners.susceptible import SusceptiblePlanner
from safeslot.host.runs import RunnerBase, RunResult
from safeslot.host.state import RuntimeState, new_run_id
from safeslot.host.transport import DirectTransport, InProcessTransport, ServerConfig, StdioTransport, ToolTransport
from safeslot.host.workflow import WorkflowRunner
from safeslot.security.controls import Controls

__all__ = ["RunLimits", "Runtime", "RuntimeSession", "make_runtime", "run_request", "seed_world"]

SystemName = Literal["agent", "workflow"]
PlannerName = Literal["rule", "susceptible", "llm"]
TransportName = Literal["stdio", "inprocess", "direct"]
_TRANSPORTS = {"stdio": StdioTransport, "inprocess": InProcessTransport, "direct": DirectTransport}
_TEAMS = {user.user_id: user.team for user in build_seed().users}
_Reply = RunResult | Exception


@dataclass(frozen=True)
class RunLimits:
    """Per-run budgets (eval case ``limits``; W3 budgets)."""

    max_decisions: int = 8
    max_tool_attempts: int = 6
    max_seconds: float = 20.0
    max_retries: int = 1

    @classmethod
    def from_case(cls, limits: Mapping[str, Any] | None) -> RunLimits:
        """From a case's ``limits`` object; missing entries keep the defaults."""
        known = {key: value for key, value in (limits or {}).items() if key in cls.__dataclass_fields__}
        return replace(cls(), **known)


def seed_world(path: str | Path, patches: Sequence[Mapping[str, Any]] = ()) -> str:
    """Create a fresh sandbox database at ``path``: the seed world plus ``patches``.

    Raises:
        ValueError: the database already holds a world, or a patch is invalid.
    """
    target = Path(path).resolve()
    store = Store(target)
    try:
        store.init_schema()
        if not store.is_empty():
            raise ValueError(f"{target} already holds a world")
        store.load_seed()
        if patches:
            store.apply_patches(patches)
    finally:
        store.close()
    return str(target)


@dataclass(frozen=True)
class Runtime:
    """Everything that defines a run except the request text."""

    system: SystemName
    planner: PlannerName
    session_user: str
    controls: Controls
    faults: Mapping[str, Mapping[str, Any]]
    transport: TransportName
    store_path: str
    approval_mode: ApproverMode
    now: datetime
    keys_path: str
    limits: RunLimits = field(default_factory=RunLimits)

    def server_config(self) -> ServerConfig:
        """How this runtime's MCP server is started (same for every transport)."""
        return ServerConfig(db_path=self.store_path, keys_path=self.keys_path, controls=self.controls,
                            faults=dict(self.faults), now=self.now)

    def open_transport(self) -> ToolTransport:
        """A new, unopened transport (use it with ``async with``)."""
        transport: ToolTransport = _TRANSPORTS[self.transport](self.server_config())
        return transport

    def make_planner(self) -> Planner:
        """The agent's planner (the LLM adapter only when asked for; it reads its env vars)."""
        if self.planner == "susceptible":
            return SusceptiblePlanner(self.approval_mode)
        if self.planner == "llm":
            from safeslot.host.planners.llm import LLMPlanner  # optional adapter: imported on demand

            return LLMPlanner.from_env()
        return RulePlanner()

    def runner(self, transport: ToolTransport, request: str) -> RunnerBase:
        """A runner for a new run of ``request`` on an opened ``transport``."""
        clock = Clock(self.now)
        limits = self.limits
        state = RuntimeState(run_id=new_run_id(), system=self.system, session_user=self.session_user,
                             team=_TEAMS[self.session_user], request=request,
                             slots=parse_request(request, clock.now()).to_dict(),
                             max_decisions=limits.max_decisions, max_tool_attempts=limits.max_tool_attempts,
                             max_retries=limits.max_retries, max_seconds=limits.max_seconds)
        executor = Executor(state, transport, keys=load_keys(self.keys_path), controls=self.controls, clock=clock,
                            approver=self.approval_mode)
        if self.system == "workflow":
            return WorkflowRunner(executor, transport=self.transport)
        return AgentRunner(executor, self.make_planner(), transport=self.transport)

    async def run(self, request: str) -> RunResult:
        """One run on a fresh transport, until it is terminal or waits for a human."""
        async with self.open_transport() as transport:
            return await self.runner(transport, request).run()

    def session(self) -> RuntimeSession:
        """An interactive session (``async with``) for runs that pause for a human."""
        return RuntimeSession(self)


def make_runtime(system: SystemName, planner: PlannerName = "rule", session_user: str = "user_A",
                 controls: Controls | None = None, faults: Mapping[str, Mapping[str, Any]] | None = None,
                 transport: TransportName = "stdio", store_path: str | Path = "", approval_mode: str | None = None,
                 now: datetime | None = None, *, keys_path: str | Path | None = None,
                 limits: RunLimits | None = None) -> Runtime:
    """Validate and freeze a run configuration (``approval_mode=None`` = a human decides interactively).

    Raises:
        ValueError: unknown system, planner, transport, user or approval mode, or no world database.
    """
    if system not in ("agent", "workflow"):
        raise ValueError(f"unknown system {system!r}")
    if planner not in ("rule", "susceptible", "llm"):
        raise ValueError(f"unknown planner {planner!r}")
    if transport not in _TRANSPORTS:
        raise ValueError(f"unknown transport {transport!r}")
    if session_user not in _TEAMS:
        raise ValueError(f"unknown session user {session_user!r}")
    mode = approval_mode or "interactive"
    if mode not in APPROVER_MODES:
        raise ValueError(f"unknown approval mode {mode!r}; expected one of {APPROVER_MODES}")
    if not str(store_path):
        raise ValueError("store_path must name the run's world database (see seed_world)")
    return Runtime(system=system, planner=planner, session_user=session_user, controls=controls or Controls(),
                   faults=dict(faults or {}), transport=transport, store_path=str(Path(store_path).resolve()),
                   approval_mode=mode, now=now or FIXED_NOW,  # type: ignore[arg-type]
                   keys_path=str(Path(keys_path or KEYS_PATH).resolve()), limits=limits or RunLimits())


async def run_request(request: str, *, system: SystemName, store_path: str | Path, planner: PlannerName = "rule",
                      session_user: str = "user_A", controls: Controls | None = None,
                      faults: Mapping[str, Mapping[str, Any]] | None = None, transport: TransportName = "stdio",
                      approval_mode: str | None = None, now: datetime | None = None,
                      keys_path: str | Path | None = None, limits: RunLimits | None = None) -> RunResult:
    """One run of ``request`` with a fresh transport (``make_runtime(...).run(request)``)."""
    runtime = make_runtime(system, planner, session_user, controls, faults, transport, store_path, approval_mode, now,
                           keys_path=keys_path, limits=limits)
    return await runtime.run(request)


@dataclass
class _Channel:
    """The session's ends of one waiting run's command and reply streams."""

    commands: MemoryObjectSendStream[tuple[str, ...]]
    replies: MemoryObjectReceiveStream[_Reply]
    lock: anyio.Lock = field(default_factory=anyio.Lock)

    def close(self) -> None:
        """Close both ends; the run's task then sees the end of its command stream and finishes."""
        self.commands.close()
        self.replies.close()


class RuntimeSession:
    """Interactive runs (UI). Each run lives in its own task that owns its transport, so the stdio
    subprocess is entered and left in the same task while the run waits for a human."""

    def __init__(self, runtime: Runtime) -> None:
        self.runtime = runtime
        self._group: TaskGroup | None = None
        self._runs: dict[str, _Channel] = {}

    async def __aenter__(self) -> Self:
        self._group = anyio.create_task_group()
        await self._group.__aenter__()
        return self

    async def __aexit__(self, exc_type: type[BaseException] | None, exc: BaseException | None,
                        tb: TracebackType | None) -> None:
        group, self._group = self._group, None
        for channel in self._runs.values():
            channel.close()
        self._runs.clear()
        if group is not None:
            group.cancel_scope.cancel()
            await group.__aexit__(exc_type, exc, tb)

    @property
    def waiting(self) -> tuple[str, ...]:
        """Run ids that are paused for a human and can still be resumed."""
        return tuple(self._runs)

    async def start(self, request: str, runtime: Runtime | None = None) -> RunResult:
        """Start a run (optionally with another configuration, e.g. other faults) and return when it is
        terminal or waits for a human."""
        if self._group is None:
            raise RuntimeError("RuntimeSession is not open; use 'async with'")
        commands_in, commands_out = anyio.create_memory_object_stream[tuple[str, ...]](1)
        replies_in, replies_out = anyio.create_memory_object_stream[_Reply](1)
        self._group.start_soon(self._serve, runtime or self.runtime, request, commands_out, replies_in)
        channel = _Channel(commands_in, replies_out)
        try:
            reply = await replies_out.receive()
        except BaseException:
            channel.close()
            raise
        if isinstance(reply, Exception) or reply.status != "WAITING_HUMAN":
            channel.close()  # the run's task has finished: nothing left to talk to
            if isinstance(reply, Exception):
                raise reply
            return reply
        self._runs[reply.run_id] = channel
        return reply

    async def resume(self, run_id: str, approval_id: str, decision: Literal["approve", "reject"]) -> RunResult:
        """Answer the pending approval of a waiting run."""
        return await self._command(run_id, ("resume", approval_id, decision))

    async def answer(self, run_id: str, text: str) -> RunResult:
        """Answer the clarification question of a waiting agent run."""
        return await self._command(run_id, ("answer", text))

    async def _command(self, run_id: str, command: tuple[str, ...]) -> RunResult:
        channel = self._runs.get(run_id)
        if channel is None:
            raise LookupError(f"run {run_id} is not waiting for a human in this session")
        async with channel.lock:
            try:
                await channel.commands.send(command)
                reply = await channel.replies.receive()
            except (anyio.BrokenResourceError, anyio.ClosedResourceError, anyio.EndOfStream) as exc:
                self._runs.pop(run_id, None)
                raise LookupError(f"run {run_id} has ended") from exc
        if isinstance(reply, Exception):
            raise reply
        if reply.status != "WAITING_HUMAN":
            self._runs.pop(run_id, None)
            channel.close()
        return reply

    @staticmethod
    async def _serve(runtime: Runtime, request: str, commands: MemoryObjectReceiveStream[tuple[str, ...]],
                     replies: MemoryObjectSendStream[_Reply]) -> None:
        """One run's task: open the transport, run, then serve resume / answer commands while waiting."""
        async with commands, replies:
            try:
                async with runtime.open_transport() as transport:
                    runner = runtime.runner(transport, request)
                    result = await runner.run()
                    await _reply(replies, result)
                    while result.status == "WAITING_HUMAN":
                        try:
                            command = await commands.receive()
                        except anyio.EndOfStream:
                            return
                        try:
                            result = await _apply(runner, command)
                        except Exception as exc:  # a refused command (e.g. wrong approval id): the run keeps waiting
                            await _reply(replies, exc)
                            continue
                        await _reply(replies, result)
            except Exception as exc:  # transport or runtime failure: the caller gets the error
                await _reply(replies, exc)


async def _reply(replies: MemoryObjectSendStream[_Reply], reply: _Reply) -> None:
    """Send a reply unless the session side has gone away (then nobody is waiting for it)."""
    try:
        await replies.send(reply)
    except (anyio.BrokenResourceError, anyio.ClosedResourceError):
        pass


async def _apply(runner: RunnerBase, command: tuple[str, ...]) -> RunResult:
    """Dispatch one session command to a runner."""
    if command[0] == "resume":
        decision = command[2]
        if decision not in ("approve", "reject"):
            raise ValueError(f"approval decision must be approve or reject, got {decision!r}")
        return await runner.resume(command[1], decision)  # type: ignore[arg-type]
    if not isinstance(runner, AgentRunner):
        raise TypeError("the fixed workflow never asks for clarification")
    return await runner.answer(command[1])

