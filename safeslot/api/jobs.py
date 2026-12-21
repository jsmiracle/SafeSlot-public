"""Evaluation jobs and their results files (SPEC §8 ``/api/jobs``, ``/api/results``).

A job is the SPEC §10 CLI run through :mod:`safeslot.api.evaljob` -- ``python -m safeslot.api.evaljob <kind> --out
<var>/jobs/{job_id} --progress <var>/jobs/{job_id}.jsonl`` (+ ``--split/--seed/--n/--workers`` from the request
body) -- started as a subprocess in its own process group, at most one running job per kind. Its output goes to
``<var>/jobs/{job_id}.log``; its state is read back from the progress JSON lines and the exit code.

A job never writes ``results/latest``: the pre-registered results stay exactly as the release run left them, and a
re-run from the web lands in its own folder ``<var>/jobs/{job_id}/``, served by ``GET /api/results/{name}?job=…``
and labelled as a new run by the UI. Every sandbox world it makes stays under the API's var folder: the evaluation's
runtime folder is moved there (``SAFESLOT_JOB_VAR``, :mod:`safeslot.api.evaljob`) and its temporary folders go to
``<var>/sandboxes/job-{job_id}`` (``TMPDIR``), removed when the job ends. A ``leak`` job scans the other results, so
its folder starts as a copy of ``results/latest`` (the other files and their traces, not the official ``leak.json``):
the ``leak.json`` there is always the job's own. Results are served by allow-listed name only.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import shlex
import shutil
import signal
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

import anyio
from anyio.abc import Process, TaskGroup
from pydantic import BaseModel, ConfigDict, Field

from safeslot.api.evaljob import ENV_JOB_VAR
from safeslot.config import ROOT, TZ

__all__ = ["JOB_RESULTS", "RESULT_NAMES", "Job", "JobBody", "JobError", "JobManager", "job_result_file",
           "result_file"]

# kind -> the results file it produces (SPEC §12)
JOB_RESULTS = {"eval": "summary", "policy": "policy", "selftest": "selftest", "security": "security",
               "ablation": "ablation", "fuzz": "fuzz", "leak": "leak", "redteam": "redteam"}
RESULT_NAMES = ("summary", "runs", "selftest", "policy", "security", "ablation", "fuzz", "leak", "redteam",
                "tools_list")
JOB_ID = re.compile(r"^JOB-[0-9A-F]{8}$")
LOG_TAIL_LINES = 20
MAX_RUNNING_JOBS = 2  # jobs of different kinds running at once in the whole app (429 SERVER_BUSY beyond)
_STOP_GRACE_S = 5.0


class JobBody(BaseModel):
    """``POST /api/jobs/{kind}`` options; each maps to the CLI flag of the same name."""

    model_config = ConfigDict(extra="forbid", strict=True)

    n: int | None = Field(default=None, ge=1, le=2_000)  # fuzz examples / red-team variants (official: 100 / 48)
    seed: int | None = Field(default=None, ge=0, le=2**31 - 1)
    split: Literal["dev", "frozen", "all"] | None = None
    workers: int | None = Field(default=None, ge=1, le=8)

    def flags(self) -> list[str]:
        """``--split dev --seed 7 …`` for the options that were given."""
        return [part for name in ("split", "seed", "n", "workers") if getattr(self, name) is not None
                for part in (f"--{name}", str(getattr(self, name)))]


class JobError(Exception):
    """A job or results request the API refuses: HTTP ``status`` with an error ``code``."""

    def __init__(self, status: int, code: str, message: str, **extra: Any) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.extra = extra


def _now() -> str:
    return datetime.now(TZ).isoformat(timespec="seconds")


@dataclass(eq=False)
class Job:
    """One evaluation subprocess."""

    job_id: str
    kind: str
    argv: list[str]
    out_dir: Path
    progress_path: Path
    log_path: Path
    tmp_dir: Path
    process: Process
    started_at: str
    returncode: int | None = None
    finished_at: str | None = None

    @property
    def running(self) -> bool:
        """The process has not been reaped yet."""
        return self.finished_at is None


class JobManager:
    """Starts evaluation jobs and reports their progress.

    ``jobs_dir`` (``<var>/jobs``) holds every job's output folder, progress file and log; ``official`` is the
    read-only ``results/latest`` a ``leak`` job starts from; ``var_dir`` is the API's runtime folder the job's
    evaluation keeps its sandboxes and keys in.
    """

    def __init__(self, jobs_dir: Path, official: Path, command: Sequence[str], *, var_dir: Path,
                 cwd: Path = ROOT) -> None:
        self.jobs_dir = jobs_dir
        self.official = official
        self.command = tuple(command)
        self.var_dir = var_dir
        self.cwd = cwd
        self._jobs: dict[str, Job] = {}
        self._group: TaskGroup | None = None
        self._lock = anyio.Lock()

    def attach(self, group: TaskGroup) -> None:
        """Watch every job's process from ``group`` (the app's lifespan task group)."""
        self._group = group

    async def start(self, kind: str, body: JobBody) -> Job:
        """Start ``python -m safeslot.api.evaljob <kind> --out <var>/jobs/<job_id>``.

        Raises:
            JobError: unknown kind (404), a job of this kind is still running (409, ``job_id``), or
                :data:`MAX_RUNNING_JOBS` jobs are running already (429 ``SERVER_BUSY``).
        """
        if kind not in JOB_RESULTS:
            raise JobError(404, "UNKNOWN_JOB_KIND", f"unknown job kind {kind!r}; expected one of {sorted(JOB_RESULTS)}")
        if self._group is None:
            raise JobError(503, "NOT_READY", "the job manager is not running")
        async with self._lock:
            running = next((job for job in self._jobs.values() if job.kind == kind and job.running), None)
            if running is not None:
                raise JobError(409, "JOB_RUNNING", f"a {kind} job is already running", job_id=running.job_id)
            busy = [job.job_id for job in self._jobs.values() if job.running]
            if len(busy) >= MAX_RUNNING_JOBS:
                raise JobError(429, "SERVER_BUSY", f"{len(busy)} evaluation jobs are running; try again when one ends",
                               running=busy)
            job_id = "JOB-" + secrets.token_hex(4).upper()
            out, tmp = self.jobs_dir / job_id, self.var_dir / "sandboxes" / f"job-{job_id}"
            await anyio.to_thread.run_sync(self._prepare, kind, out, tmp)
            progress, log = self.jobs_dir / f"{job_id}.jsonl", self.jobs_dir / f"{job_id}.log"
            argv = [*self.command, kind, "--out", str(out), "--progress", str(progress), *body.flags()]
            env = {**os.environ, "PYTHONUNBUFFERED": "1", ENV_JOB_VAR: str(self.var_dir), "TMPDIR": str(tmp)}
            with log.open("wb") as handle:
                process = await anyio.open_process(argv, stdin=subprocess.DEVNULL, stdout=handle,
                                                   stderr=subprocess.STDOUT, cwd=self.cwd, start_new_session=True,
                                                   env=env)
            job = Job(job_id=job_id, kind=kind, argv=argv, out_dir=out, progress_path=progress, log_path=log,
                      tmp_dir=tmp, process=process, started_at=_now())
            self._jobs[job_id] = job
        self._group.start_soon(self._watch, job)
        return job

    def get(self, job_id: str) -> Job:
        """A job started by this process.

        Raises:
            JobError: 404 for any other id.
        """
        job = self._jobs.get(job_id)
        if job is None:
            raise JobError(404, "NOT_FOUND", f"no job {job_id}")
        return job

    def view(self, job: Job) -> dict[str, Any]:
        """``GET /api/jobs/{job_id}``: ``{status, progress, log_tail, result_name, out}`` and the job's facts."""
        lines = _json_lines(job.progress_path)
        final = next((line for line in reversed(lines) if "status" in line), None)
        last = next((line for line in reversed(lines) if "done" in line), None)
        if job.running:
            status = "running"
        elif job.returncode == 0 and (final is None or final.get("status") == "ok"):
            status = "done"
        else:
            status = "error"
        result = str((final or {}).get("result") or "").removesuffix(".json")
        progress = {"done": 0, "total": None, "msg_ko": "시작하는 중"}
        if last is not None:
            progress = {key: last[key] for key in ("done", "total", "msg_ko", "msg_ru") if key in last}
        return {"job_id": job.job_id, "kind": job.kind, "status": status, "progress": progress,
                "log_tail": _tail(job.log_path, LOG_TAIL_LINES), "result_name": result or JOB_RESULTS[job.kind],
                "out": f"jobs/{job.job_id}", "returncode": job.returncode, "started_at": job.started_at,
                "finished_at": job.finished_at, "command": self._display(job.argv)}

    def shutdown(self) -> None:
        """Stop every running job's process group (app shutdown); the watchers reap them."""
        for job in self._jobs.values():
            if job.running:
                _signal_group(job.process, signal.SIGTERM)

    def _prepare(self, kind: str, out: Path, tmp: Path) -> None:
        """The job's own output folder (for ``leak``: a copy of the official results it scans, without their
        ``leak.json``, so only the job's own scan is ever served as its result) and temporary folder."""
        self.jobs_dir.mkdir(parents=True, exist_ok=True)
        out.mkdir()
        tmp.mkdir(parents=True, exist_ok=True)
        if kind == "leak" and self.official.is_dir():
            for source in self.official.glob("*.json"):
                if source.name != f"{JOB_RESULTS['leak']}.json":
                    shutil.copy2(source, out / source.name)
            if (self.official / "traces").is_dir():
                shutil.copytree(self.official / "traces", out / "traces")

    def _display(self, argv: Sequence[str]) -> str:
        """The command line without host paths: ``python``, folders relative to the var folder, file names."""
        shown: list[str] = []
        for index, part in enumerate(argv):
            if index == 0 and part == sys.executable:
                shown.append("python")
                continue
            path = Path(part)
            if path.is_absolute():
                try:
                    shown.append(path.relative_to(self.var_dir).as_posix())
                except ValueError:
                    shown.append(path.name)
            else:
                shown.append(part)
        return shlex.join(shown)

    async def _watch(self, job: Job) -> None:
        """Reap the job's process; on cancellation (shutdown) stop its whole process group first."""
        process = job.process
        try:
            await process.wait()
        finally:
            with anyio.CancelScope(shield=True):
                if process.returncode is None:
                    _signal_group(process, signal.SIGTERM)
                    with anyio.move_on_after(_STOP_GRACE_S):
                        await process.wait()
                if process.returncode is None:
                    _signal_group(process, signal.SIGKILL)
                    await process.wait()
                await process.aclose()
                shutil.rmtree(job.tmp_dir, ignore_errors=True)
                job.returncode = process.returncode
                job.finished_at = _now()


def _signal_group(process: Process, signum: int) -> None:
    """Signal the job's whole process group (the CLI and the MCP servers it started)."""
    try:
        os.killpg(process.pid, signum)
    except (ProcessLookupError, PermissionError):  # gone, or only unreaped zombies left (macOS: EPERM)
        pass


def _json_lines(path: Path) -> list[dict[str, Any]]:
    """The parseable JSON objects of a progress file (a line being written may be incomplete)."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return []
    out: list[dict[str, Any]] = []
    for line in text.splitlines():
        try:
            value = json.loads(line)
        except ValueError:
            continue
        if isinstance(value, dict):
            out.append(value)
    return out


def _tail(path: Path, count: int) -> list[str]:
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except FileNotFoundError:
        return []
    return lines[-count:]


def _allowed(name: str) -> None:
    if name not in RESULT_NAMES:
        raise JobError(404, "UNKNOWN_RESULT", f"unknown results file {name!r}; expected one of {list(RESULT_NAMES)}")


def result_file(results_dir: Path, name: str) -> Path:
    """``results_dir/{name}.json`` for an allow-listed ``name`` (the official results).

    Raises:
        JobError: 404 ``UNKNOWN_RESULT`` for another name, 404 ``NOT_GENERATED`` while the file is missing.
    """
    _allowed(name)
    path = results_dir / f"{name}.json"
    if not path.is_file():
        raise JobError(404, "NOT_GENERATED", f"{name}.json has not been generated yet; run its job")
    return path


def job_result_file(jobs_dir: Path, job_id: str, name: str) -> Path:
    """``<var>/jobs/{job_id}/{name}.json``: what the job ``job_id`` wrote, for an allow-listed ``name``.

    Raises:
        JobError: 404 ``UNKNOWN_RESULT`` for another name, 404 ``NOT_FOUND`` for a malformed job id or a file the
            job did not write (yet).
    """
    _allowed(name)
    path = jobs_dir / job_id / f"{name}.json" if JOB_ID.match(job_id) else None
    if path is None or not path.is_file():
        raise JobError(404, "NOT_FOUND", f"job {job_id} has no {name}.json")
    return path
