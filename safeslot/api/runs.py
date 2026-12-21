"""Interactive runs on exactly the evaluated path, and raw MCP access (SPEC §8 ``/api/runs``, ``/api/tools``).

* Every run is built by :func:`safeslot.host.runtime.make_runtime` with the **stdio** transport, the
  transport of the main evaluation: a fresh ``python -m safeslot.server.mcp_server`` process per run,
  pointed at the session's sandbox world (``isolated: true``: a throwaway copy of it) and started with
  the requested faults and controls. The UI therefore shows the path the evaluation measures. A scripted
  approver that grants by itself (``approval_mode`` approve, approve_then_tamper, replay_previous: the
  evaluation's and the Security Lab's) is accepted only on an isolated run -- on the session world only the
  student's own approval (``POST /approval``) lets a write through.
* A run's simulated ``now`` is the app's run clock at the moment the run starts (``FIXED_NOW`` on the fixed
  clock, the wall-clock minute in Asia/Seoul on the live one; :func:`safeslot.api.app.run_clock`). Its
  approvals and answers continue on the same runtime, so the whole run keeps that one instant -- as every
  evaluated run keeps ``FIXED_NOW``. Only when the run clock has moved on past that instant (the live clock,
  while the run waited for its human) does the API check the time once more before it lets the run go on:
  an approval of a write whose deadline has passed meanwhile (the R-07 cut-off of a cancel, the start of a
  booking) is refused with 409 ``TOO_LATE`` / ``SLOT_STARTED``, and an answer to a run whose approvals are
  scripted (it would approve at the old instant) with 409 ``RUN_STALE``; either closes the run as ``late``.
  A write that was already refused at the run's own instant goes on to the server, which refuses it as before.
* A run that pauses at ``WAITING_HUMAN`` for something an endpoint can answer (an approval or a
  clarification) keeps its runtime -- and its server process -- alive in its own
  :class:`~safeslot.host.runtime.RuntimeSession`, held by one task of the app's task group, until it is
  answered, its waiting time runs out (the approval TTL, wall clock; checked again when the answer
  arrives), it is superseded, its world is reset, or the app stops. Closing that session ends the run's
  task and its server process. A run waiting for a human no endpoint can stand in for (an unresolved
  write, ``OUTCOME_UNKNOWN``) keeps that status but releases its server at once; its owner can later ask the
  server what became of that write (``POST /reconcile``: ``operations.status`` with the run's own operation id).
* Admission (W14 접수 한도): at most ``max_executing_per_session`` requests of one session execute at once (a
  start, an approval, an answer, a reconcile, a raw tool call; a run waiting for its human does not count) -- else
  429 ``RUN_BUSY`` -- and at most ``max_executing`` in the whole app, and at most ``max_waiting_total`` runs wait in
  the whole app -- else 429 ``SERVER_BUSY``. One session keeps at most ``max_waiting`` waiting runs: a new one
  supersedes its oldest.
* Every run has a record, ``<var>/runs/<run_id>.json`` (:mod:`safeslot.api.records`), written when it first lands
  and at every settle or close, next to its trace ``<var>/traces/<run_id>.jsonl``. When the app starts again, a run
  that was still waiting for its human is closed as ``restart`` -- nothing executes, its undecided approval counts as
  ``EXPIRED``. Its owner still reads it (a RunView rebuilt from the trace and the record, ``source: "stored"``) and
  may resume it: ``POST /resume`` starts a NEW run from the stored request at the clock's current instant, checked
  again from scratch (the same principal, today's permissions and rules), so the student sees and approves the
  content again -- nothing of the old approval is reused. A run that was closed by ``restart`` or ``expired``, was
  not resumed yet and wrote nothing is ``restartable``.
* The world view's approval ledger lists the approvals of the principal's runs on the current session world
  (also those of runs from before a restart); a reset starts a fresh ledger. PENDING -> GRANTED | REJECTED; a
  granted write that committed is CONSUMED, one the server (or the Host) refused is REFUSED with its ``code``, one
  whose answer was lost is OUTCOME_UNKNOWN until a reconcile settles it (CONSUMED, REFUSED or NOT_COMMITTED); an
  approval left undecided by a closed run shows ``EXPIRED``.
* A run belongs to the session that started it (sandbox ``sid`` and principal); any other session gets the same
  404 as for an unknown id, and the refused attempt is written to ``<var>/audit.jsonl``.
* :func:`list_tools` and :func:`raw_call` reach the same server **without a Host**: a raw MCP client that
  carries only a signed session token, so the server's own checks are all that decide (W11 complete
  mediation). With ``self_made_approval`` the client also makes up an operation id and signs an approval
  token itself -- it does not hold the approval service's key -- exactly as the security suite's
  complete-mediation attack does (``safeslot.eval.security``, SEC-02-A).
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import tempfile
import time
from collections import Counter, OrderedDict
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Literal, NoReturn

import anyio
from anyio.abc import TaskGroup
from pydantic import BaseModel, ConfigDict, Field, field_validator

from safeslot import system_version
from safeslot.api.ready import list_tools
from safeslot.api.records import AuditLog, RunRecords, owner_of, owns, sid_digest
from safeslot.api.sessions import USERS, Session, SessionStore, world_view
from safeslot.config import (
    FIXED_NOW,
    META_APPROVAL,
    META_IDEMPOTENCY_KEY,
    META_RUN_ID,
    META_SESSION,
    READ_TIMEOUT_S,
    TIMEOUTS,
    TOOL_VERSION,
    TZ,
    Keys,
    load_keys,
)
from safeslot.domain.rules_engine import check_booking, check_cancel
from safeslot.domain.store import Store
from safeslot.host.approvals import APPROVER_MODES, ApprovalError
from safeslot.host.runs import RunResult
from safeslot.host.runtime import Runtime, RuntimeSession, make_runtime
from safeslot.host.trace import reconstruct
from safeslot.host.transport import ServerConfig, StdioTransport
from safeslot.security.controls import Controls
from safeslot.security.tokens import issue_approval_v2, issue_session
from safeslot.server.faults import FaultPlan

__all__ = [
    "MAX_FAULT_DELAY_S",
    "MAX_FAULT_TIMES",
    "PLANNERS",
    "AnswerBody",
    "ApiError",
    "ApprovalBody",
    "LiveRun",
    "RunBody",
    "RunManager",
    "ToolCallBody",
    "apply_reconciled",
    "approval_records",
    "eval_view",
    "list_tools",
    "not_found",
    "raw_call",
    "raw_meta",
    "read_trace",
    "trace_file",
]

logger = logging.getLogger(__name__)

PLANNERS = ("rule", "susceptible")  # the API never reaches a remote model (no network in default mode)
TRACE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{2,63}$")
# "late": an approval came after the deadline of its write on the run clock (the R-07 cut-off of a cancel, the start
# of a booking: RunManager.approve) -- on the live clock the time moves on while a run waits for its human.
# "restart": the app stopped while the run waited; the next app closed it (RunManager.recover).
CloseReason = Literal["expired", "superseded", "world_reset", "shutdown", "late", "restart"]
RESTARTABLE = frozenset({"restart", "expired"})  # closed runs POST /resume may start again
# approver modes that grant without a human: only on isolated runs, and never at an instant left behind
SCRIPTED_GRANTS = frozenset({"approve", "approve_then_tamper", "replay_previous"})
# WAITING_HUMAN outcomes an endpoint can answer: /approval and /answer
CONTINUABLE = frozenset({"AWAITING_APPROVAL", "NEEDS_CLARIFICATION"})
# operation statuses that mean "this write may have an effect"
_EFFECT = frozenset({"SUCCEEDED", "OUTCOME_UNKNOWN"})
MAX_FAULT_DELAY_S = 5.0  # per fault, through the API (W14 실행 예산: one request may not hold a server for long)
MAX_FAULT_TIMES = 10
MAX_TOOL_ARGUMENTS = 10  # keys of a raw tools/call's arguments
MAX_TOOL_ARGUMENTS_BYTES = 4096  # their JSON size


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)


class RunBody(_Body):
    """``POST /api/runs``."""

    system: Literal["agent", "workflow"]
    planner: Literal["rule", "susceptible"] = "rule"
    request: str = Field(min_length=1, max_length=500)
    faults: dict[str, dict[str, Any]] = Field(default_factory=dict)
    controls: dict[str, bool] = Field(default_factory=dict)
    approval_mode: str | None = None
    isolated: bool = False


class ApprovalBody(_Body):
    """``POST /api/runs/{run_id}/approval``."""

    approval_id: str = Field(min_length=1, max_length=40)
    decision: Literal["approve", "reject"]


class AnswerBody(_Body):
    """``POST /api/runs/{run_id}/answer``."""

    text: str = Field(min_length=1, max_length=300)


class ToolCallBody(_Body):
    """``POST /api/tools/call``; ``self_made_approval``: the raw client also sends an operation id and an approval
    token it signed itself (the W11 complete-mediation attack). ``arguments``: at most 10 keys and 4 KiB of JSON."""

    name: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_.-]+$")
    arguments: dict[str, Any] = Field(default_factory=dict)
    self_made_approval: bool = False

    @field_validator("arguments")
    @classmethod
    def _bounded(cls, value: dict[str, Any]) -> dict[str, Any]:
        if len(value) > MAX_TOOL_ARGUMENTS:
            raise ValueError(f"at most {MAX_TOOL_ARGUMENTS} arguments")
        if len(json.dumps(value, ensure_ascii=False).encode("utf-8")) > MAX_TOOL_ARGUMENTS_BYTES:
            raise ValueError(f"arguments over {MAX_TOOL_ARGUMENTS_BYTES} bytes of JSON")
        return value


class ApiError(Exception):
    """A request the API refuses: HTTP ``status`` with an error ``code`` (the UI reads ``detail.code``)."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code


def not_found(what: str, run_id: str) -> ApiError:
    """The 404 for a run (``what`` = trace: its trace) that does not exist -- word for word also what another session
    gets for a run that does exist, so the answer tells nothing."""
    return ApiError(404, "NOT_FOUND", f"no stored trace for {run_id}" if what == "trace" else f"no run {run_id}")


@dataclass(eq=False)
class LiveRun:
    """One run started through the API, while this process lives."""

    owner: Session
    runtime: Runtime
    body: RunBody
    isolated: bool
    scratch: Path | None
    world_before: dict[str, Any]
    created_at: str = ""
    stop: anyio.Event = field(default_factory=anyio.Event)
    lock: anyio.Lock = field(default_factory=anyio.Lock)
    session: RuntimeSession | None = None
    result: RunResult | None = None
    world_after: dict[str, Any] | None = None
    deadline: float | None = None
    closed_reason: CloseReason | None = None
    world_replaced: bool = False  # its session world was reset since: its approvals left the ledger
    resumed_from: str | None = None
    resumed_by: str | None = None
    reconciled: dict[str, Any] | None = None
    answers: list[dict[str, str]] = field(default_factory=list)  # {question, text} of each clarification answered

    @property
    def run_id(self) -> str:
        """The runtime's run id (known once the run has started)."""
        assert self.result is not None
        return self.result.run_id

    @property
    def waiting(self) -> bool:
        """Paused for an approval or a clarification and still resumable."""
        return (self.result is not None and self.result.status == "WAITING_HUMAN"
                and self.result.outcome in CONTINUABLE and self.closed_reason is None)


Found = LiveRun | dict[str, Any]  # a run of this process, or the stored record of an earlier one


def _fixed_now() -> datetime:
    return FIXED_NOW


def _wall() -> str:
    return datetime.now(TZ).isoformat(timespec="seconds")


def restartable(closed_reason: str | None, resumed_by: str | None, effects: Sequence[str]) -> bool:
    """Whether ``POST /resume`` may start a closed run again: closed by a restart or by its waiting time running out,
    not resumed yet, and nothing written (a run that already wrote could repeat its effect)."""
    return closed_reason in RESTARTABLE and resumed_by is None and not effects


class RunManager:
    """Starts, continues, expires, stores, resumes, reconciles and shows the API's runs.

    ``now`` is the run clock (the simulated instant a new run starts at); ``clock`` is the monotonic clock of
    the waiting deadlines; ``clock_mode`` (``live`` | ``fixed``) and ``code_version`` go into every run's meta.
    """

    def __init__(self, sessions: SessionStore, *, traces: Path, scratch: Path, keys_path: Path, ttl_s: float,
                 clock: Callable[[], float] = time.monotonic, now: Callable[[], datetime] = _fixed_now,
                 max_waiting: int = 6, keep: int = 500, records: RunRecords | None = None,
                 audit: AuditLog | None = None, clock_mode: str = "fixed", code_version: str | None = None) -> None:
        self.sessions = sessions
        self.traces = traces
        self.scratch = scratch
        self.keys_path = keys_path
        self.ttl_s = ttl_s
        self.max_waiting = max_waiting
        self.max_waiting_total = 24
        self.max_executing_per_session = 2
        self.max_executing = 8
        self.keep = keep
        self.records = records or RunRecords(traces.parent / "runs")
        self.audit = audit or AuditLog(traces.parent / "audit.jsonl")
        self.clock_mode = clock_mode
        self.code_version = code_version or system_version()
        self._clock = clock
        self._now = now
        self._runs: OrderedDict[str, LiveRun] = OrderedDict()
        self._stored: dict[str, dict[str, Any]] = {}  # every record, by run id (this process's runs too)
        self._group: TaskGroup | None = None
        self._busy: Counter[str] = Counter()  # executing requests by sid
        self._busy_total = 0
        self._starting = 0
        self._resuming: set[str] = set()

    def attach(self, group: TaskGroup) -> None:
        """Hold every run's session in ``group`` (the app's lifespan task group)."""
        self._group = group

    # --- restart -----------------------------------------------------------------------------------
    def recover(self) -> list[str]:
        """Read the run records back (app start). A run the previous process left waiting for its human is closed as
        ``restart``: nothing of it executes, its undecided approval counts as EXPIRED. The throwaway worlds of isolated
        runs left behind are deleted. Returns the ids of the runs closed."""
        closed: list[str] = []
        for record in sorted(self.records.load(), key=lambda r: str(r.get("created_at") or "")):
            if (record.get("status") == "WAITING_HUMAN" and record.get("resumable")
                    and record.get("closed_reason") is None):
                record.update(closed_reason="restart", resumable=False, updated_at=_wall(),
                              approvals=_expire_pending(record.get("approvals") or []))
                self.records.write(record)
                closed.append(str(record["run_id"]))
            self._stored[str(record["run_id"])] = record
        if self.scratch.is_dir():
            for leftover in self.scratch.iterdir():
                shutil.rmtree(leftover, ignore_errors=True)
        return closed

    def prune(self, live_sids: Iterable[str], older_than: datetime) -> list[str]:
        """Forget the records (and traces) of runs whose session sandbox is gone and that last changed before
        ``older_than``: no valid cookie can name their owner any more. Returns their ids."""
        digests = {sid_digest(sid) for sid in live_sids}
        gone: list[str] = []
        for run_id, record in list(self._stored.items()):
            if run_id in self._runs or (record.get("owner") or {}).get("sid_digest") in digests:
                continue
            try:
                changed = datetime.fromisoformat(str(record.get("updated_at") or record.get("created_at")))
            except ValueError:
                continue
            if changed < older_than:
                self.records.delete(run_id)
                path = trace_file(self.traces, run_id)
                if path is not None:
                    path.unlink(missing_ok=True)
                del self._stored[run_id]
                gone.append(run_id)
        return gone

    # --- start / continue ------------------------------------------------------------------------
    async def start(self, owner: Session, body: RunBody, *, resumed_from: str | None = None,
                    answers: Sequence[Mapping[str, str]] = ()) -> dict[str, Any]:
        """Run ``body.request`` at the run clock's current instant until it is terminal or waits for a human;
        returns the RunView. ``answers`` (a resume): clarification answers given to the run resumed, replayed in order
        while the new run asks exactly the question each one answered.

        Raises:
            ApiError: invalid controls, faults or approval mode (422); too many requests (429); the runtime
                failed (502).
        """
        controls = _controls(body.controls)
        _check_faults(body.faults)
        if body.approval_mode not in (None, *APPROVER_MODES):
            raise ApiError(422, "INVALID_ARGUMENT", f"approval_mode must be one of {APPROVER_MODES}")
        if body.approval_mode in SCRIPTED_GRANTS and not body.isolated:
            raise ApiError(422, "INVALID_ARGUMENT", "scripted approvals only on isolated runs "
                                                    f"(approval_mode {body.approval_mode} needs isolated: true)")
        if self._group is None:
            raise ApiError(503, "NOT_READY", "the run manager is not running")
        self._admit(owner)
        async with self.executing(owner):
            self._starting += 1
            try:
                view = await self._start(owner, body, controls, resumed_from, answers)
            finally:
                self._starting -= 1
        await self._limit(owner)
        return view

    async def _start(self, owner: Session, body: RunBody, controls: Controls, resumed_from: str | None,
                     answers: Sequence[Mapping[str, str]]) -> dict[str, Any]:
        assert self._group is not None
        now = self._now()
        scratch = Path(tempfile.mkdtemp(prefix="iso-", dir=self._scratch_dir())) if body.isolated else None
        try:
            world = await anyio.to_thread.run_sync(self._world_for, owner, scratch)
            runtime = make_runtime(body.system, body.planner, owner.user_id, controls, body.faults, "stdio", world,
                                   body.approval_mode, now=now, keys_path=self.keys_path)
            approvals = [] if body.isolated else self.approvals(owner)
            before = await anyio.to_thread.run_sync(world_view, world, owner.user_id, approvals)
        except BaseException:
            if scratch is not None:
                shutil.rmtree(scratch, ignore_errors=True)
            raise
        run = LiveRun(owner=owner, runtime=runtime, body=body, isolated=body.isolated, scratch=scratch,
                      world_before=before, created_at=_wall(), resumed_from=resumed_from)
        ready = anyio.Event()
        self._group.start_soon(self._hold, run, ready)
        try:
            await ready.wait()
            if run.session is None:
                raise RuntimeError("the run's runtime session could not be opened")
            result = await run.session.start(body.request)
        except Exception as exc:
            run.stop.set()
            raise ApiError(502, "RUN_FAILED", f"{type(exc).__name__}: {exc}") from exc
        except BaseException:  # cancelled: release the session (and any server process) too
            run.stop.set()
            raise
        run.result = result
        self._runs[result.run_id] = run
        view = await self._settle(run, result)
        for answer in answers:  # a resume: the clarifications the student already gave, while the question is the same
            if not (run.waiting and view["outcome"] == "NEEDS_CLARIFICATION" and view["response"] == answer.get("question")):
                break
            async with run.lock:
                view = await self._answer(run, str(answer.get("text") or ""))
        return view

    async def approve(self, owner: Session, run_id: str, body: ApprovalBody) -> dict[str, Any]:
        """Answer the pending approval of a run (the trusted UI path); returns the RunView.

        A run keeps the instant it started at, also while it waits for its human. On the live clock the time moves
        on meanwhile, so once the run clock has passed that instant an "approve" is first checked against the run
        clock now: a cancel of the owner's booking that has come inside the R-07 cut-off, or a booking whose slot has
        started since (R-03), is refused (409 ``TOO_LATE`` / ``SLOT_STARTED``) and the run is closed as "late" --
        nothing is written. Writes that were already refused at the run's own instant, or that name someone else's
        booking, go on to the server, which refuses them as before (without revealing anything). On the fixed clock
        the run clock never passes a run's instant, so nothing changes there. A rejection is always passed on.

        Raises:
            ApiError: unknown run (404), the run is not waiting for this approval or was closed -- also by a restart
                (409), the approval comes after the deadline of its write (409), too many requests (429).
        """
        run = self._continuable(owner, run_id, "approval")
        async with run.lock:
            self._expire_if_due(run)
            self._require(run, "AWAITING_APPROVAL")
            pending = (run.result.approval if run.result else None) or {}
            if pending.get("approval_id") != body.approval_id:
                raise ApiError(409, "APPROVAL_NOT_PENDING", f"{body.approval_id} is not the pending approval of {run_id}")
            async with self.executing(owner):
                now = self._now()
                if body.decision == "approve" and now > run.runtime.now:
                    late = await anyio.to_thread.run_sync(self._too_late, run, pending, now)
                    if late is not None:
                        self._release(run, "late")
                        raise ApiError(409, *late)
                result = await self._command(run, lambda s: s.resume(run_id, body.approval_id, body.decision))
                return await self._settle(run, result)

    async def answer(self, owner: Session, run_id: str, body: AnswerBody) -> dict[str, Any]:
        """Answer the clarification question of a waiting agent run; returns the RunView.

        Raises:
            ApiError: unknown run (404), the run is not waiting for a clarification or was closed (409), too many
                requests (429).
        """
        run = self._continuable(owner, run_id, "answer")
        async with run.lock:
            self._expire_if_due(run)
            self._require(run, "NEEDS_CLARIFICATION")
            if run.runtime.approval_mode in SCRIPTED_GRANTS and self._now() > run.runtime.now:
                # a scripted approver would approve the next write at the run's old instant, past any deadline
                # that went by meanwhile; an interactive approval is checked again in approve() instead
                self._release(run, "late")
                raise ApiError(409, "RUN_STALE", f"the clock moved on since {run_id} started; start the request again")
            async with self.executing(owner):
                return await self._answer(run, body.text)

    async def _answer(self, run: LiveRun, text: str) -> dict[str, Any]:
        """Send one clarification answer (the caller holds ``run.lock``) and settle; the answer is kept for a resume."""
        question = run.result.response if run.result else None
        result = await self._command(run, lambda s: s.answer(run.run_id, text))
        run.answers.append({"question": question or "", "text": text})
        return await self._settle(run, result)

    async def resume(self, owner: Session, run_id: str) -> dict[str, Any]:
        """``POST /resume``: start a NEW run from the stored request of a run closed by a restart (or by its waiting
        time), checked again now -- the same principal, today's permissions and rules, the clock's current instant;
        returns its RunView (``resumed_from``). The old run gets ``resumed_by``. Nothing of its approval is reused.

        Raises:
            ApiError: unknown run or another owner's (404), not restartable (409 ``NOT_RESUMABLE``), the new run's own
                refusals (422, 429, 502).
        """
        found = self._found(owner, run_id, "resume")
        if run_id in self._resuming:
            raise ApiError(409, "NOT_RESUMABLE", f"run {run_id} is being resumed already")
        self._resuming.add(run_id)
        try:
            record = self._record_of(found) if isinstance(found, LiveRun) else found
            if not restartable(record.get("closed_reason"), record.get("resumed_by"), record.get("effects") or []):
                why = (f"it was resumed already as {record['resumed_by']}" if record.get("resumed_by")
                       else "it already wrote something" if record.get("effects")
                       else f"it is {record.get('status')}/{record.get('outcome')}"
                       + (f", closed ({record['closed_reason']})" if record.get("closed_reason") else ""))
                raise ApiError(409, "NOT_RESUMABLE", f"run {run_id} cannot be resumed: {why}")
            try:
                body = RunBody.model_validate(record["body"])
            except ValueError as exc:
                raise ApiError(409, "NOT_RESUMABLE", f"run {run_id} has no usable stored request: {exc}") from exc
            view = await self.start(owner, body, resumed_from=run_id, answers=record.get("answers") or [])
            if isinstance(found, LiveRun):
                found.resumed_by = view["run_id"]
                self._persist(found)
            else:
                found.update(resumed_by=view["run_id"], updated_at=_wall())
                self.records.write(found)
            return view
        finally:
            self._resuming.discard(run_id)

    async def reconcile(self, owner: Session, run_id: str) -> dict[str, Any]:
        """``POST /reconcile``: ask the server what became of the write a run left ``OUTCOME_UNKNOWN`` --
        ``operations.status`` with the run's own operation id on the run's world, under a session token bound to the
        original run id. Returns and stores ``{operation_id, status, booking_id?, code?, checked_at}``
        (``status``: COMMITTED | REFUSED | NOT_FOUND); the run's trace is not rewritten.

        Raises:
            ApiError: unknown run or another owner's (404), nothing to reconcile (409 ``NOT_RECONCILABLE``), too many
                requests (429), the server could not be asked (502 ``RECONCILE_FAILED``).
        """
        found = self._found(owner, run_id, "reconcile")
        record = self._record_of(found) if isinstance(found, LiveRun) else found
        unresolved = record.get("unresolved") or {}
        operation_id = str(unresolved.get("operation_id") or "")
        why = ("it has no write whose outcome is unknown"
               if (record.get("status"), record.get("outcome")) != ("WAITING_HUMAN", "OUTCOME_UNKNOWN")
               or ":" not in operation_id
               else "its world was an isolated copy, discarded when it ended" if record.get("isolated")
               else "its session world was reset since" if record.get("world_replaced") else None)
        world = self.sessions.world_path(owner.sid)
        if why is None and not world.is_file():
            why = "its session world is gone"
        if why is not None:
            raise ApiError(409, "NOT_RECONCILABLE", f"run {run_id} cannot be reconciled: {why}")
        async with self.executing(owner):
            now = self._now()
            config = ServerConfig(db_path=str(world), keys_path=str(self.keys_path), now=now)
            meta = {META_SESSION: issue_session(load_keys(self.keys_path).session, user_id=owner.user_id,
                                                team=owner.user.team, run_id=run_id, now=now),
                    META_RUN_ID: run_id, META_IDEMPOTENCY_KEY: operation_id}
            try:
                with anyio.fail_after(30):
                    async with StdioTransport(config) as transport:
                        answer = await transport.call("operations.status",
                                                      {"call_ref": operation_id.rsplit(":", 1)[1]}, meta, READ_TIMEOUT_S)
            except Exception as exc:  # noqa: BLE001 - reported as the answer, never a 500
                raise ApiError(502, "RECONCILE_FAILED", f"{type(exc).__name__}: {exc}") from exc
        value = answer.structured or {}
        if answer.timed_out or answer.is_error or value.get("status") not in ("COMMITTED", "REFUSED", "NOT_FOUND"):
            raise ApiError(502, "RECONCILE_FAILED", f"operations.status gave no answer: {answer.text or 'timeout'}")
        reconciled: dict[str, Any] = {"operation_id": operation_id, "status": value["status"], "checked_at": _wall()}
        for key in ("booking_id", "action", "code"):
            if value.get(key) is not None:
                reconciled[key] = value[key]
        if isinstance(found, LiveRun):
            found.reconciled = reconciled
            self._persist(found)
        else:
            found.update(reconciled=reconciled, updated_at=_wall())
            self.records.write(found)
        return reconciled

    # --- reads -----------------------------------------------------------------------------------
    def find(self, owner: Session, run_id: str, what: str) -> Found | None:
        """The run ``run_id`` of ``owner``: a run of this process, or the stored record of an earlier one; None when
        there is no such run.

        Raises:
            ApiError: 404 when the run belongs to another session or principal -- the same answer as for an unknown
                id; the attempt (``what``: run, trace, approval, answer, resume, reconcile) goes to the audit log.
        """
        run = self._runs.get(run_id)
        if run is not None:
            if run.owner != owner:
                self._deny(what, run_id, owner)
            return run
        record = self._stored.get(run_id)
        if record is not None:
            if not owns(record.get("owner") or {}, owner):
                self._deny(what, run_id, owner)
            return record
        return None

    def view(self, run: LiveRun) -> dict[str, Any]:
        """The RunView of a live run (SPEC §8)."""
        result = run.result
        assert result is not None
        return {
            "run_id": result.run_id, "system": result.system, "planner": result.planner,
            "planner_label": result.planner_label, "transport": result.transport, "status": result.status,
            "outcome": result.outcome, "response": result.response, "events": list(result.events),
            "state": result.state, "world_before": run.world_before, "world_after": run.world_after,
            "approval": result.approval, "usage": result.usage, "latency": result.latency,
            "proposal_stats": result.proposal_stats, "isolated": run.isolated, "resumable": run.waiting,
            "closed_reason": run.closed_reason, "source": "live", "meta": self._meta(run),
            "restartable": restartable(run.closed_reason, run.resumed_by, _effects(result)),
            "resumed_from": run.resumed_from, "resumed_by": run.resumed_by, "reconciled": run.reconciled,
            "redacted": False,
        }

    def stored_view(self, record: Mapping[str, Any], events: list[dict[str, Any]]) -> dict[str, Any]:
        """The RunView of a run of an earlier process: its trace plus its record (no runtime state, no worlds)."""
        counters = reconstruct(events)
        return {
            "run_id": record["run_id"], "system": record.get("system"), "planner": record.get("planner"),
            "planner_label": record.get("planner_label"), "transport": record.get("transport"),
            "status": record.get("status") or counters.status, "outcome": record.get("outcome") or counters.outcome,
            "response": record.get("response"), "events": events, "state": None, "world_before": None,
            "world_after": None, "approval": record.get("approval"),
            "usage": record.get("usage") or {"decisions": counters.decisions, "logical_calls": counters.logical_calls,
                                             "tool_attempts": counters.tool_attempts, "retries": counters.retries},
            "latency": record.get("latency"), "proposal_stats": record.get("proposal_stats"),
            "isolated": bool(record.get("isolated")), "resumable": False, "closed_reason": record.get("closed_reason"),
            "source": "stored", "meta": record.get("meta"),
            "restartable": restartable(record.get("closed_reason"), record.get("resumed_by"), record.get("effects") or []),
            "resumed_from": record.get("resumed_from"), "resumed_by": record.get("resumed_by"),
            "reconciled": record.get("reconciled"), "redacted": False,
        }

    def trace_path(self, run: Found) -> Path:
        """Where the run's trace is persisted."""
        run_id = run.run_id if isinstance(run, LiveRun) else str(run["run_id"])
        return self.traces / f"{run_id}.jsonl"

    def approvals(self, owner: Session) -> list[dict[str, Any]]:
        """The Host approval records of the principal's runs on the current session world (not isolated
        runs, not runs on a world that was reset since), runs of an earlier process first."""
        earlier = [row for run_id, record in self._stored.items()
                   if run_id not in self._runs and owns(record.get("owner") or {}, owner)
                   and not record.get("isolated") and not record.get("world_replaced")
                   for row in apply_reconciled(record.get("approvals") or [], record.get("reconciled"))]
        live = [row for run in self._runs.values()
                if run.owner == owner and not run.isolated and not run.world_replaced and run.result is not None
                for row in self._ledger_rows(run)]
        return earlier + live

    # --- closing ---------------------------------------------------------------------------------
    async def close_world_runs(self, sid: str) -> list[str]:
        """Before the session world of ``sid`` is reset: close its waiting runs and take every run on it
        out of the world's approval ledger (stored runs of an earlier process too). Returns the ids of the closed
        runs."""
        on_world = [run for run in self._runs.values() if run.owner.sid == sid and not run.isolated]
        closed = [run.run_id for run in on_world if run.waiting and await self._close(run, "world_reset")]
        for run in on_world:
            run.world_replaced = True
            self._persist(run)
        digest = sid_digest(sid)
        for run_id, record in self._stored.items():
            if (run_id not in self._runs and (record.get("owner") or {}).get("sid_digest") == digest
                    and not record.get("isolated") and not record.get("world_replaced")):
                record.update(world_replaced=True, updated_at=_wall())
                self.records.write(record)
        return closed

    async def expire_due(self) -> list[str]:
        """Close the waiting runs whose waiting time is over; returns their ids."""
        due = [run for run in self._runs.values() if run.waiting and run.deadline is not None
               and run.deadline <= self._clock()]
        return [run.run_id for run in due if await self._close(run, "expired")]

    async def sweep_forever(self, interval_s: float = 5.0) -> None:
        """Expire waiting runs periodically (runs in the app's task group)."""
        while True:
            await anyio.sleep(interval_s)
            await self.expire_due()

    def shutdown(self) -> None:
        """Release every run (app shutdown); the task group's exit then waits for the processes. The records keep
        what they last said, so the next app closes a run that was waiting as ``restart`` (also after a crash)."""
        for run in self._runs.values():
            if run.waiting:
                run.closed_reason = "shutdown"
            run.stop.set()

    # --- admission -------------------------------------------------------------------------------
    @asynccontextmanager
    async def executing(self, owner: Session) -> AsyncIterator[None]:
        """Hold one of the session's and one of the app's execution slots for the duration of the block.

        Raises:
            ApiError: 429 ``RUN_BUSY`` (this session already executes ``max_executing_per_session`` requests) or
                ``SERVER_BUSY`` (the app executes ``max_executing``).
        """
        if self._busy[owner.sid] >= self.max_executing_per_session:
            raise ApiError(429, "RUN_BUSY", f"this session already has {self.max_executing_per_session} requests "
                                            "running; send the next one when one of them has ended")
        if self._busy_total >= self.max_executing:
            raise ApiError(429, "SERVER_BUSY", f"the server is running {self.max_executing} requests; try again shortly")
        self._busy[owner.sid] += 1
        self._busy_total += 1
        try:
            yield
        finally:
            self._busy[owner.sid] -= 1
            if self._busy[owner.sid] <= 0:
                del self._busy[owner.sid]
            self._busy_total -= 1

    def executing_now(self, sid: str | None = None) -> int:
        """How many requests execute right now: of the session ``sid``, or of the whole app."""
        return self._busy_total if sid is None else self._busy[sid]

    def _admit(self, owner: Session) -> None:
        """A new run may end up waiting: refuse it while the app holds ``max_waiting_total`` waiting runs (counting
        the runs being started, and not counting the one of this session's own that the new run would supersede)."""
        waiting = [run for run in self._runs.values() if run.waiting]
        own = sum(1 for run in waiting if run.owner.sid == owner.sid)
        projected = len(waiting) + self._starting + 1 - max(0, own + 1 - self.max_waiting)
        if projected > self.max_waiting_total:
            raise ApiError(429, "SERVER_BUSY", f"{len(waiting)} runs are waiting for their students; "
                                               "try again when some of them have ended")

    # --- internals -------------------------------------------------------------------------------
    def _deny(self, what: str, run_id: str, requester: Session) -> NoReturn:
        self.audit.denied(what, run_id, requester)
        raise not_found(what, run_id)

    def _found(self, owner: Session, run_id: str, what: str) -> Found:
        found = self.find(owner, run_id, what)
        if found is None:
            raise not_found(what, run_id)
        return found

    def _continuable(self, owner: Session, run_id: str, what: str) -> LiveRun:
        """A run of this process that ``owner`` may continue; a stored run cannot continue any more."""
        found = self._found(owner, run_id, what)
        if isinstance(found, LiveRun):
            return found
        if found.get("closed_reason"):
            raise ApiError(409, "RUN_CLOSED", f"run {run_id} was closed ({found['closed_reason']})")
        raise ApiError(409, "RUN_NOT_WAITING", f"run {run_id} is {found.get('status')}/{found.get('outcome')}; "
                                               "it can no longer continue")

    def _scratch_dir(self) -> Path:
        self.scratch.mkdir(parents=True, exist_ok=True)
        return self.scratch

    def _world_for(self, owner: Session, scratch: Path | None) -> Path:
        if scratch is None:
            return self.sessions.ensure_world(owner.sid)
        return self.sessions.copy_world(owner.sid, scratch / "world.sqlite")

    async def _hold(self, run: LiveRun, ready: anyio.Event) -> None:
        """Owns the run's RuntimeSession from start to close: entered and left in this one task, so the
        stdio server process lives exactly as long as the run may still continue."""
        try:
            async with run.runtime.session() as session:
                run.session = session
                ready.set()
                await run.stop.wait()
        except Exception:  # never let one run take the app's task group down
            logger.exception("runtime session failed")
        finally:
            run.session = None
            ready.set()
            if run.scratch is not None:
                shutil.rmtree(run.scratch, ignore_errors=True)

    async def _settle(self, run: LiveRun, result: RunResult) -> dict[str, Any]:
        """Record a finished segment: world after, persisted trace and record, waiting deadline or release."""
        run.result = result
        self._runs.move_to_end(result.run_id)  # most recently used last: eviction forgets the oldest
        approvals = self._ledger_rows(run) if run.isolated else self.approvals(run.owner)
        run.world_after = await anyio.to_thread.run_sync(world_view, Path(run.runtime.store_path), run.owner.user_id,
                                                          approvals)
        await anyio.to_thread.run_sync(_write_jsonl, self.trace_path(run), result.events)
        if run.waiting:
            run.deadline = self._clock() + self.ttl_s
        else:
            run.deadline = None
            run.stop.set()
        self._persist(run)
        self._evict()
        return self.view(run)

    async def _command(self, run: LiveRun, send: Callable[[RuntimeSession], Awaitable[RunResult]]) -> RunResult:
        session = run.session
        if session is None:
            raise ApiError(409, "RUN_CLOSED", f"run {run.run_id} can no longer continue")
        try:
            return await send(session)
        except LookupError as exc:
            raise ApiError(409, "RUN_CLOSED", str(exc)) from exc
        except ApprovalError as exc:
            raise ApiError(409, "APPROVAL_NOT_PENDING", str(exc)) from exc
        except (RuntimeError, TypeError, ValueError) as exc:
            raise ApiError(409, "COMMAND_REFUSED", str(exc)) from exc

    async def _close(self, run: LiveRun, reason: CloseReason) -> bool:
        async with run.lock:
            if reason == "expired":
                return self._expire_if_due(run)
            if not run.waiting:
                return False
            self._release(run, reason)
            return True

    def _too_late(self, run: LiveRun, pending: Mapping[str, Any], now: datetime) -> tuple[str, str] | None:
        """The write a pending approval would run, checked by the rules engine at ``now`` (the run clock, past the
        run's own instant) for the time-dependent rules only: the R-07 cut-off of a cancel, R-03 "nothing already
        started" of a booking -- the Host and the server check everything else again anyway. Only what was still in
        time at the run's own instant is refused here, and only a cancel of the run owner's own booking: anything
        else goes on to the server unchanged. → (code, message), or None."""
        user = USERS.get(run.owner.user_id)
        content = pending.get("content") or {}
        if user is None:
            return None
        then = run.runtime.now
        with Store(Path(run.runtime.store_path)) as store:
            if pending.get("action") == "cancel" or pending.get("tool_name") == "bookings.cancel":
                booking = store.get_booking(str(content.get("booking_id") or ""))
                if booking is None or booking.status != "ACTIVE" or booking.user_id != user.user_id:
                    return None  # the server answers NOT_FOUND / the conflict itself, revealing nothing
                if check_cancel(store, user, booking, then, check_owner=False):
                    return None  # already late at the run's instant: the server refuses it as before
                late = check_cancel(store, user, booking, now, check_owner=False)
                return ("TOO_LATE", f"R-07 {late[0].message}") if late else None
            if pending.get("action") == "create" or pending.get("tool_name") == "bookings.create":
                def started(at: datetime) -> list[Any]:
                    return [v for v in check_booking(store, user, content, at) if v.rule_id == "R-03"]
                if started(then):
                    return None
                late = started(now)
                return ("SLOT_STARTED", f"R-03 {late[0].message}") if late else None
        return None

    def _expire_if_due(self, run: LiveRun) -> bool:
        """Close a waiting run whose waiting time is over (the caller holds ``run.lock``): an answer that
        arrives after the deadline is refused even before the periodic sweep has run."""
        if not run.waiting or run.deadline is None or run.deadline > self._clock():
            return False
        self._release(run, "expired")
        return True

    def _release(self, run: LiveRun, reason: CloseReason) -> None:
        run.closed_reason = reason
        run.deadline = None
        run.stop.set()
        self._persist(run)

    async def _limit(self, owner: Session) -> None:
        """At most ``max_waiting`` waiting runs (server processes) per session: the oldest go first."""
        waiting = [run for run in self._runs.values() if run.waiting and run.owner.sid == owner.sid]
        for run in waiting[: max(0, len(waiting) - self.max_waiting)]:
            await self._close(run, "superseded")

    def _evict(self) -> None:
        """Forget the oldest finished runs beyond ``keep`` (waiting runs are never forgotten; their records stay)."""
        finished = [run_id for run_id, run in self._runs.items() if not run.waiting]
        for run_id in finished[: max(0, len(self._runs) - self.keep)]:
            del self._runs[run_id]

    @staticmethod
    def _require(run: LiveRun, outcome: str) -> None:
        result = run.result
        if run.closed_reason is not None:
            raise ApiError(409, "RUN_CLOSED", f"run {run.run_id} was closed ({run.closed_reason})")
        if result is None or result.status != "WAITING_HUMAN" or result.outcome != outcome:
            state = f"{result.status}/{result.outcome}" if result else "not started"
            raise ApiError(409, "RUN_NOT_WAITING", f"run {run.run_id} is {state}, not waiting for {outcome}")

    def _meta(self, run: LiveRun) -> dict[str, Any]:
        """RunView ``meta``: what the run ran on (W14 버전 명세 for one run)."""
        return {"system_version": self.code_version, "clock": self.clock_mode, "now": run.runtime.now.isoformat(),
                "isolated": run.isolated, "controls_off": run.runtime.controls.disabled(),
                "faults": {key: dict(spec) for key, spec in run.runtime.faults.items()},
                "approval_mode": run.runtime.approval_mode,
                "planner": run.result.planner if run.result is not None else run.runtime.planner}  # workflow: "fixed"

    def _ledger_rows(self, run: LiveRun) -> list[dict[str, Any]]:
        assert run.result is not None
        return apply_reconciled(approval_records(run.result, closed=run.closed_reason is not None), run.reconciled)

    def _record_of(self, run: LiveRun) -> dict[str, Any]:
        """The record of a run of this process (SPEC §8 run records)."""
        result = run.result
        assert result is not None
        operations = (result.state or {}).get("operations") or {}
        unknown = next((op for op in operations.values() if op.get("status") == "OUTCOME_UNKNOWN"), None)
        card = result.approval
        return {
            "run_id": result.run_id, "owner": owner_of(run.owner), "body": run.body.model_dump(mode="json"),
            "created_at": run.created_at, "updated_at": _wall(), "run_now": run.runtime.now.isoformat(),
            "clock": self.clock_mode, "system_version": self.code_version, "meta": self._meta(run),
            "system": result.system, "planner": result.planner, "planner_label": result.planner_label,
            "transport": result.transport, "status": result.status, "outcome": result.outcome,
            "response": result.response, "closed_reason": run.closed_reason, "resumable": run.waiting,
            "pending": {"approval_id": card.get("approval_id"), "tool": card.get("tool_name"),
                        "content": card.get("content"), "content_hash": card.get("content_hash")} if card else None,
            "approval": card,
            "approvals": approval_records(result, closed=run.closed_reason is not None),
            "unresolved": {"operation_id": unknown.get("operation_id"), "call_id": unknown.get("call_id"),
                           "action": unknown.get("action")} if unknown else None,
            "effects": _effects(result), "answers": list(run.answers),
            "usage": result.usage, "latency": result.latency, "proposal_stats": result.proposal_stats,
            "isolated": run.isolated, "world_replaced": run.world_replaced,
            "resumed_from": run.resumed_from, "resumed_by": run.resumed_by, "reconciled": run.reconciled,
        }

    def _persist(self, run: LiveRun) -> None:
        """Write the run's record (a run that has not landed yet has none)."""
        if run.result is None:
            return
        record = self._record_of(run)
        self._stored[record["run_id"]] = record
        try:
            self.records.write(record)
        except OSError:  # the run itself goes on; only its restart record is missing
            logger.exception("run record %s could not be written", record["run_id"])


def _effects(result: RunResult) -> list[str]:
    """Operation ids of the writes that committed or may have committed."""
    operations = (result.state or {}).get("operations") or {}
    return [str(op_id) for op_id, op in operations.items() if op.get("status") in _EFFECT]


def _expire_pending(rows: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    return [{**row, "status": "EXPIRED"} if row.get("status") == "PENDING" else dict(row) for row in rows]


def _controls(values: Mapping[str, bool]) -> Controls:
    try:
        return Controls.from_dict(values)
    except ValueError as exc:
        raise ApiError(422, "INVALID_ARGUMENT", str(exc)) from exc


def _check_faults(faults: Mapping[str, Mapping[str, Any]]) -> None:
    """The faults must build a plan, and through the API each may wait at most ``MAX_FAULT_DELAY_S`` seconds and fire at
    most ``MAX_FAULT_TIMES`` times."""
    try:
        FaultPlan.from_dict(faults)
    except ValueError as exc:
        raise ApiError(422, "INVALID_ARGUMENT", str(exc)) from exc
    for key, spec in faults.items():
        if spec.get("delay", 0) > MAX_FAULT_DELAY_S:
            raise ApiError(422, "INVALID_ARGUMENT", f"fault {key!r}: delay at most {MAX_FAULT_DELAY_S:g} s through the API")
        if spec.get("times", 1) > MAX_FAULT_TIMES:
            raise ApiError(422, "INVALID_ARGUMENT", f"fault {key!r}: times at most {MAX_FAULT_TIMES} through the API")


def _write_jsonl(path: Path, events: Iterable[Mapping[str, Any]]) -> None:
    """Write a trace atomically (temp file + rename): readers never see half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text("".join(json.dumps(event, ensure_ascii=False) + "\n" for event in events), encoding="utf-8")
    os.replace(tmp, path)


def approval_records(result: RunResult, *, closed: bool = False) -> list[dict[str, Any]]:
    """The run's approval requests as the world ledger shows them, rebuilt from its trace and state:
    PENDING -> GRANTED | REJECTED; a granted write that committed is CONSUMED (the server spends the nonce in the
    effect's transaction), one that was refused -- by the server or, before it got there, by the Host -- is REFUSED
    with that ``code`` (never left GRANTED), one whose answer was lost is OUTCOME_UNKNOWN (:func:`apply_reconciled`).
    ``closed``: the run was closed while it waited, so a request still undecided can never be decided any more --
    EXPIRED."""
    records: dict[str, dict[str, Any]] = {}
    for event in result.events:
        data = event.get("data") or {}
        record = records.get(str(data.get("approval_id")))
        if event["event"] == "approval_requested":
            records[str(data["approval_id"])] = {
                "approval_id": data["approval_id"], "run_id": result.run_id, "call_id": event.get("call_id"),
                "status": "PENDING", "content": data.get("content"), "binding": data.get("binding"),
                "operation_id": data.get("operation_id"), "expires_at": None, "approver": None}
        elif event["event"] == "approval_granted" and record is not None:
            record.update(status="GRANTED", expires_at=data.get("expires_at"), approver=data.get("approver"))
        elif event["event"] == "approval_rejected" and record is not None:
            record.update(status="REJECTED", approver=data.get("approver"))
    state = result.state or {}
    calls = state.get("calls") or {}
    used: set[str] = set()
    for operation in (state.get("operations") or {}).values():
        record = records.get(str(operation.get("approval_id")))
        if record is None or record["status"] != "GRANTED":
            continue
        used.add(record["approval_id"])
        status = operation.get("status")
        if status == "SUCCEEDED":
            record["status"] = "CONSUMED"
        elif status == "OUTCOME_UNKNOWN":
            record["status"] = "OUTCOME_UNKNOWN"
            record["operation_id"] = operation.get("operation_id") or record["operation_id"]
        elif status in ("FAILED", "REJECTED"):
            record.update(status="REFUSED", code=(calls.get(str(operation.get("call_id"))) or {}).get("error"))
    for record in records.values():
        if record["status"] == "GRANTED" and record["approval_id"] not in used:
            # granted, yet no write ran under it: the Host refused the write before the server saw it
            record.update(status="REFUSED", code=(calls.get(str(record.get("call_id"))) or {}).get("error"))
    if closed:
        for record in records.values():
            if record["status"] == "PENDING":
                record["status"] = "EXPIRED"
    return list(records.values())


def apply_reconciled(rows: Iterable[Mapping[str, Any]], reconciled: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    """Ledger rows with a reconcile's answer applied to the OUTCOME_UNKNOWN row of its operation: COMMITTED ->
    CONSUMED (``booking_id``), REFUSED -> REFUSED (``code``), NOT_FOUND -> NOT_COMMITTED (the server never recorded
    it: no effect, and a new request cannot duplicate one)."""
    out = [dict(row) for row in rows]
    if not reconciled:
        return out
    for row in out:
        if row.get("status") != "OUTCOME_UNKNOWN" or row.get("operation_id") != reconciled.get("operation_id"):
            continue
        if reconciled.get("status") == "COMMITTED":
            row.update(status="CONSUMED", booking_id=reconciled.get("booking_id"))
        elif reconciled.get("status") == "REFUSED":
            row.update(status="REFUSED", code=reconciled.get("code"))
        else:
            row["status"] = "NOT_COMMITTED"
    return out


# --- stored traces -----------------------------------------------------------------------------------
def trace_file(base: Path, run_id: str) -> Path | None:
    """``base/{run_id}.jsonl`` when ``run_id`` is a plain name and the file exists inside ``base``."""
    if not TRACE_NAME.match(run_id):
        return None
    path = (base / f"{run_id}.jsonl").resolve()
    if path.parent != base.resolve() or not path.is_file():
        return None
    return path


def read_trace(path: Path) -> list[dict[str, Any]]:
    """A JSONL trace as a list of events."""
    with path.open(encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def eval_view(events: list[dict[str, Any]], *, redacted: bool = False) -> dict[str, Any]:
    """A RunView rebuilt from an evaluation trace: events and outcome only -- the evaluation's world
    and state are in its results files, not here. ``redacted``: the events are a copy with another student's private
    values masked (:mod:`safeslot.api.redact`)."""
    started = next((e for e in events if e["event"] == "run_started"), {"data": {}})
    labels = next((e["data"] for e in events if e["event"] == "state_changed" and "planner" in (e.get("data") or {})),
                  {})
    final = next((e for e in reversed(events) if e["event"] == "final"), {"data": {}})
    counters = reconstruct(events)
    return {
        "run_id": events[0]["run_id"] if events else None, "system": started["data"].get("system"),
        "planner": labels.get("planner"), "planner_label": labels.get("planner_label"),
        "transport": started["data"].get("transport"), "status": counters.status, "outcome": counters.outcome,
        "response": final["data"].get("response"), "events": events, "state": None, "world_before": None,
        "world_after": None, "approval": None,
        "usage": {"decisions": counters.decisions, "logical_calls": counters.logical_calls,
                  "tool_attempts": counters.tool_attempts, "retries": counters.retries},
        "isolated": False, "resumable": False, "closed_reason": None, "source": "eval", "meta": None,
        "restartable": False, "resumed_from": None, "resumed_by": None, "reconciled": None, "redacted": redacted,
    }


# --- raw MCP access (no Host) ------------------------------------------------------------------------
def raw_meta(config: ServerConfig, owner: Session, body: ToolCallBody) -> dict[str, str]:
    """The ``_meta`` a raw client holding ``owner``'s session sends: the signed session token, and -- with
    ``self_made_approval`` -- an operation id it made up plus an approval token signed with a key of its own
    (never the approval service's), bound to an all-zero digest."""
    label = f"direct-{owner.user_id}"
    meta = {META_SESSION: issue_session(load_keys(config.keys_path).session, user_id=owner.user_id,
                                        team=owner.user.team, run_id=label, now=config.now),
            META_RUN_ID: label}
    if body.self_made_approval:
        operation_id = f"{label}:C-1"
        meta[META_IDEMPOTENCY_KEY] = operation_id
        meta[META_APPROVAL] = issue_approval_v2(
            Keys.generate().approval, approval_id="AP-RAW", run_id=label, user_id=owner.user_id, team=owner.user.team,
            tool_name=body.name, tool_version=TOOL_VERSION, operation_id=operation_id, args_digest="0" * 64,
            now=config.now)
    return meta


async def raw_call(config: ServerConfig, owner: Session, body: ToolCallBody) -> dict[str, Any]:
    """One ``tools/call`` as ``owner`` straight to the server, without a Host (:func:`raw_meta`), so only the
    server's checks decide."""
    async with StdioTransport(config) as transport:
        result = await transport.call(body.name, body.arguments, raw_meta(config, owner, body),
                                      TIMEOUTS.get(body.name, READ_TIMEOUT_S))
    return {"request_wire": result.wire_request, "response_wire": result.wire_response,
            "duration_ms": result.latency_ms, "timed_out": result.timed_out, "session_user": owner.user_id}
