"""FastAPI app (SPEC §8): the API under ``/api/*`` and the static web UI at ``/``.

    .venv/bin/python -m uvicorn safeslot.api.app:app --port 8000

Every ``/api`` route is registered before ``web/`` is mounted at ``/``, and a catch-all answers any
other ``/api/*`` request with a JSON 404, so the static placeholder ``web/api/meta`` (there only for a
plain static server) can never shadow ``GET /api/meta``. Every answer carries the cache and security headers of
:mod:`safeslot.api.edge` (a Content-Security-Policy whose script hash is computed from ``web/index.html`` at start),
and a request body over 64 KiB is a 413 before anything parses it. Every endpoint except ``/api/meta`` (liveness),
``/api/ready`` (readiness) and ``/api/login`` needs the session cookie. Request bodies are strict JSON
(:mod:`safeslot.api.bodies`); any malformed or invalid body is a 422 ``INVALID_ARGUMENT`` that says where and why,
without echoing the rejected value.

The app's clock (``Settings.clock``, env ``SAFESLOT_CLOCK``) is what runs, raw tool calls and new sandbox
worlds take as "now" (:func:`run_clock`): ``live`` (the default) follows the wall clock in Asia/Seoul to the
minute, and a new or reset world has the seed bookings moved to keep their place around today; ``fixed`` keeps
everything at ``FIXED_NOW``, as the evaluation does (``python -m safeslot.api.snapshot`` records on it). The
evaluation itself never goes through the API, and the API never writes ``results/latest``: a job started from the
web writes its own folder (:mod:`safeslot.api.jobs`).

With ``SAFESLOT_DEMO_PIN`` set, ``POST /api/login`` needs ``{user_id, pin}`` with that PIN (401 ``PIN_REQUIRED`` /
``PIN_WRONG``); unset -- the local demo -- it needs only the user id. ``/api/meta`` says which (``auth.pin_required``).
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import os
import platform
import sys
from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime
from importlib.metadata import version as package_version
from pathlib import Path
from typing import Any, Literal

import anyio
from fastapi import Depends, FastAPI, Query, Request, Response
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

from safeslot import __version__, system_version
from safeslot.api.bodies import StrictJSONRoute
from safeslot.api.edge import MAX_BODY_BYTES, BodyLimit, SecurityHeaders, content_security_policy, inline_script_hashes
from safeslot.api.jobs import JOB_RESULTS, JobBody, JobError, JobManager, job_result_file, result_file
from safeslot.api.presets import presets_payload
from safeslot.api.ready import ToolsCache, readiness
from safeslot.api.redact import redact_events
from safeslot.api.runs import (
    PLANNERS,
    AnswerBody,
    ApiError,
    ApprovalBody,
    LiveRun,
    RunBody,
    RunManager,
    ToolCallBody,
    eval_view,
    list_tools,
    not_found,
    raw_call,
    read_trace,
    trace_file,
)
from safeslot.api.sessions import (
    COOKIE_NAME,
    COOKIE_TTL,
    USERS,
    Session,
    SessionError,
    SessionStore,
    shifted_seed,
    world_view,
)
from safeslot.config import FIXED_NOW, LIMITS, RESULTS, TZ, TZ_NAME, VAR, WEB, load_keys
from safeslot.domain.rag import corpus_hash
from safeslot.domain.seed import Seed, build_seed
from safeslot.eval.common import (
    DEV_CASES,
    FROZEN_CASES,
    PROTOCOL_VERSION,
    FrozenHashMismatch,
    load_cases,
    preregistered_frozen_sha,
    sha256_file,
)
from safeslot.host.approvals import APPROVER_MODES
from safeslot.host.registry import REGISTRY
from safeslot.host.transport import ServerConfig
from safeslot.security.controls import CONTROL_INFO
from safeslot.server.faults import FAULT_CATALOG

__all__ = ["Settings", "create_app", "sut_hash"]

logger = logging.getLogger(__name__)

ENV_VAR_DIR = "SAFESLOT_API_VAR"
ENV_RESULTS_DIR = "SAFESLOT_API_RESULTS"
ENV_CLOCK = "SAFESLOT_CLOCK"
ENV_DEMO_PIN = "SAFESLOT_DEMO_PIN"
# Swagger UI for /api/docs, pinned (FastAPI's default floats on @5); the page is outside the app's CSP
SWAGGER_UI = "https://cdn.jsdelivr.net/npm/swagger-ui-dist@5.17.14"

ClockMode = Literal["live", "fixed"]
CLOCK_MODES: tuple[ClockMode, ...] = ("live", "fixed")
_PACKAGE = Path(__file__).resolve().parents[1]


def clock_mode(raw: str | None) -> ClockMode:
    """The clock ``SAFESLOT_CLOCK`` names: unset or empty -> ``live``; ``live`` or ``fixed`` in any case,
    surrounding blanks ignored.

    Raises:
        ValueError: any other value.
    """
    if raw is None or raw == "":
        return "live"
    for mode in CLOCK_MODES:
        if raw.strip().lower() == mode:
            return mode
    raise ValueError(f"{ENV_CLOCK} must be 'live' or 'fixed' (any case), or unset for 'live'; got {raw!r}")


def sut_hash(package: Path = _PACKAGE) -> str:
    """sha256 of the system under test, as PREREGISTRATION.md defines it (and ``presentation/build_deck.py``
    computes it): every ``safeslot/**/*.py`` outside ``safeslot/eval/`` and ``safeslot/api/``, sorted by path, each
    contributing its path relative to ``safeslot/`` + NUL + its bytes."""
    files = sorted(rel for rel in (p.relative_to(package).as_posix() for p in package.rglob("*.py"))
                   if not rel.startswith(("eval/", "api/")))
    digest = hashlib.sha256()
    for rel in files:
        digest.update(rel.encode("utf-8") + b"\0" + (package / rel).read_bytes())
    return digest.hexdigest()


@dataclass(frozen=True)
class Settings:
    """Where the app keeps its state and finds its inputs, which clock it runs on (:func:`run_clock`), its limits,
    and the optional demo PIN."""

    web_dir: Path = WEB
    var_dir: Path = VAR
    results_dir: Path = RESULTS / "latest"
    eval_command: tuple[str, ...] = (sys.executable, "-m", "safeslot.api.evaljob")
    run_ttl_s: float = LIMITS.approval_ttl_minutes * 60.0
    sweep_interval_s: float = 5.0
    clock: ClockMode = "live"
    demo_pin: str | None = None
    max_body_bytes: int = MAX_BODY_BYTES
    max_sessions: int = 200
    tools_cache_s: float = 60.0
    housekeeping_interval_s: float = 3600.0

    def __post_init__(self) -> None:
        if self.clock not in CLOCK_MODES:
            raise ValueError(f"clock must be one of {CLOCK_MODES}, not {self.clock!r}")

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Settings:
        """Defaults, with ``SAFESLOT_API_VAR`` / ``SAFESLOT_API_RESULTS`` moving the runtime folder (keys,
        sandboxes, traces, run records, jobs) and the results folder (``python -m safeslot.api.snapshot`` uses them),
        ``SAFESLOT_CLOCK`` choosing the clock (:func:`clock_mode`; unset = ``live``) and ``SAFESLOT_DEMO_PIN`` (unset
        or empty: no PIN) guarding the login.

        Raises:
            ValueError: ``SAFESLOT_CLOCK`` is set to something other than ``live`` or ``fixed``.
        """
        values = os.environ if env is None else env
        defaults = cls()
        return cls(var_dir=Path(values.get(ENV_VAR_DIR) or defaults.var_dir),
                   results_dir=Path(values.get(ENV_RESULTS_DIR) or defaults.results_dir),
                   clock=clock_mode(values.get(ENV_CLOCK)), demo_pin=values.get(ENV_DEMO_PIN) or None)

    @property
    def keys_path(self) -> Path:
        """The signing keys of this app and of the MCP servers it starts."""
        return self.var_dir / "keys.json"


def run_clock(mode: ClockMode, wall: Callable[[], datetime] | None = None) -> Callable[[], datetime]:
    """The app's run clock: the "now" of every run it starts, of its raw tool calls and of the seed layout of a
    new or reset sandbox world.

    ``fixed``: always ``FIXED_NOW``, the evaluation's instant (``wall`` is ignored). ``live``: the wall clock in
    Asia/Seoul, truncated to the minute; ``wall`` (tests) stands in for the wall clock and must return
    timezone-aware datetimes, which are converted to Asia/Seoul.
    """
    if mode == "fixed":
        return lambda: FIXED_NOW
    source = wall or (lambda: datetime.now(TZ))

    def live() -> datetime:
        value = source()
        if value.utcoffset() is None:
            raise ValueError(f"the live clock must return timezone-aware datetimes, got {value!r}")
        return value.astimezone(TZ).replace(second=0, microsecond=0)

    return live


class LoginBody(BaseModel):
    """``POST /api/login``; ``pin`` is checked only when the app has a demo PIN (``SAFESLOT_DEMO_PIN``)."""

    model_config = ConfigDict(extra="forbid", strict=True)
    user_id: str = Field(min_length=1, max_length=40)
    pin: str | None = Field(default=None, max_length=64)


class PoisonBody(BaseModel):
    """``POST /api/world/poison``."""

    model_config = ConfigDict(extra="forbid", strict=True)
    resource_id: str = Field(min_length=1, max_length=40)
    text: str = Field(max_length=500)


def _error(status: int, code: str, message: str, **extra: Any) -> JSONResponse:
    return JSONResponse({"detail": {"code": code, "message": message, **extra}}, status_code=status)


def meta_payload(clock: ClockMode, now: datetime, *, code_version: str | None = None, sut: str | None = None,
                 pin_required: bool = False) -> dict[str, Any]:
    """``GET /api/meta``: versions, the run clock, users, controls, faults catalog, tools, choices, login rule.

    ``clock`` is the app's clock mode and ``now`` the run clock's current instant (the "now" of a run started at
    this moment). ``fixed_now`` is kept as a compatibility alias of ``now``: on the fixed clock both are
    ``FIXED_NOW``, exactly what ``fixed_now`` always was. ``code_version`` / ``sut`` are the running code's
    ``system_version`` and SUT hash, computed once when the app was built (recomputed here when not given);
    ``sut_hash`` is also given at the top level.
    """
    stamp = now.isoformat()
    sut = sut or sut_hash()
    return {
        "versions": {
            "safeslot": __version__, "python": platform.python_version(), "mcp_sdk": package_version("mcp"),
            "protocol": PROTOCOL_VERSION, "system_version": code_version or system_version(), "sut_hash": sut,
            "corpus_hash": corpus_hash(build_seed().rules),
            "cases_sha": {"dev": sha256_file(DEV_CASES), "frozen": sha256_file(FROZEN_CASES),
                          "frozen_preregistered": preregistered_frozen_sha()},
        },
        "sut_hash": sut, "auth": {"pin_required": pin_required},
        "clock": clock, "now": stamp, "fixed_now": stamp, "tz": TZ_NAME,
        "users": [user.model_dump() for user in USERS.values()],
        "controls": [info.as_dict() for info in CONTROL_INFO],
        "faults": {mode: dict(info) for mode, info in FAULT_CATALOG.items()},
        "tools": [{"name": c.name, "version": c.version, "side_effect": c.side_effect, "timeout_s": c.timeout_s,
                   "retry": c.retry, "requires_approval": c.requires_approval} for c in REGISTRY.values()],
        "planners": list(PLANNERS), "systems": ["agent", "workflow"], "approval_modes": list(APPROVER_MODES),
        "approval_ttl_minutes": LIMITS.approval_ttl_minutes,
    }


def cases_payload() -> dict[str, Any]:
    """``GET /api/cases``: the dev cases, plus the frozen ones only once released with the
    pre-registered hash (``load_cases`` frozen-set discipline). UI only, never given to planners."""
    mismatch: str | None = None
    try:
        cases, not_run = load_cases("all")
    except FrozenHashMismatch as exc:
        cases, not_run, mismatch = load_cases("dev")[0], {}, str(exc)
    released = mismatch is None and "frozen" not in not_run
    note_ko = ("frozen 사례 공개됨 — 사전 등록 해시와 일치" if released
               else "frozen.jsonl 해시가 사전 등록 값과 달라 사용하지 않음" if mismatch
               else "frozen 사례는 봉인됨 — 최종 평가 전까지 공개하지 않음")
    return {"cases": cases, "frozen": {
        "released": released, "count": sum(1 for c in cases if c.get("split") == "frozen") if released else None,
        "preregistered_sha256": preregistered_frozen_sha(), "sha256": sha256_file(FROZEN_CASES),
        "not_run_reason": mismatch or not_run.get("frozen"), "note_ko": note_ko}}


def create_app(settings: Settings | None = None, *, now: Callable[[], datetime] | None = None) -> FastAPI:
    """Build the app: session store, run manager and job manager live as long as its lifespan.

    ``now`` (tests) stands in for the wall clock of the live run clock (:func:`run_clock`); the fixed clock
    ignores it.
    """
    settings = settings or Settings.from_env()
    clock = run_clock(settings.clock, now)
    code_version, sut = system_version(), sut_hash()  # what this process runs: read once, at start

    def world_seed() -> Seed:
        """The seed of a new or reset sandbox world on the live clock: laid out around the run clock's today."""
        return shifted_seed(clock().date())

    sessions = SessionStore(settings.var_dir / "sandboxes", load_keys(settings.keys_path).cookie,
                            seed=world_seed if settings.clock == "live" else None)
    runs = RunManager(sessions, traces=settings.var_dir / "traces", scratch=settings.var_dir / "isolated",
                      keys_path=settings.keys_path, ttl_s=settings.run_ttl_s, now=clock, clock_mode=settings.clock,
                      code_version=code_version)
    jobs = JobManager(settings.var_dir / "jobs", settings.results_dir, settings.eval_command, var_dir=settings.var_dir)
    tools_cache = ToolsCache(settings.tools_cache_s)
    eval_traces = settings.results_dir / "traces"
    csp = content_security_policy(inline_script_hashes(settings.web_dir / "index.html"))

    def housekeeping() -> None:
        """Sweep the sandboxes no valid cookie can name any more, and the run records of their sessions."""
        sessions.sweep(COOKIE_TTL)
        runs.prune(sessions.sids(), datetime.now(TZ) - COOKIE_TTL)

    async def housekeeping_forever() -> None:
        while True:
            await anyio.sleep(settings.housekeeping_interval_s)
            await anyio.to_thread.run_sync(housekeeping)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        await anyio.to_thread.run_sync(runs.recover)  # runs left waiting by the previous process: closed, "restart"
        await anyio.to_thread.run_sync(housekeeping)
        async with anyio.create_task_group() as group:
            runs.attach(group)
            jobs.attach(group)
            group.start_soon(runs.sweep_forever, settings.sweep_interval_s)
            group.start_soon(housekeeping_forever)
            try:
                yield
            finally:
                runs.shutdown()
                jobs.shutdown()
                group.cancel_scope.cancel()

    app = FastAPI(title="SafeSlot API", version=__version__, lifespan=lifespan, docs_url=None,
                  openapi_url="/api/openapi.json", redoc_url=None)
    app.router.route_class = StrictJSONRoute  # before any route: every body is parsed as strict JSON
    app.state.settings, app.state.sessions, app.state.runs, app.state.jobs = settings, sessions, runs, jobs
    app.state.tools_cache = tools_cache

    @app.exception_handler(ApiError)
    async def api_error(_: Request, exc: ApiError) -> JSONResponse:
        return _error(exc.status, exc.code, str(exc))

    @app.exception_handler(SessionError)
    async def no_session(_: Request, exc: SessionError) -> JSONResponse:
        return _error(401, "UNAUTHENTICATED", f"{exc}; POST /api/login first")

    @app.exception_handler(JobError)
    async def job_error(_: Request, exc: JobError) -> JSONResponse:
        return _error(exc.status, exc.code, str(exc), **exc.extra)

    @app.exception_handler(RequestValidationError)
    async def invalid_request(_: Request, exc: RequestValidationError) -> JSONResponse:
        # where and why, never the rejected value itself: echoing it back could be huge or unencodable
        errors = [{key: value for key, value in error.items() if key != "input"} for error in exc.errors()]
        return _error(422, "INVALID_ARGUMENT", "request does not match the API contract",
                      errors=jsonable_encoder(errors))

    def current(request: Request) -> Session:
        return sessions.verify(request.cookies.get(COOKIE_NAME))

    def server_config(owner: Session) -> ServerConfig:
        return ServerConfig(db_path=str(sessions.world_path(owner.sid)), keys_path=str(settings.keys_path),
                            now=clock())

    async def world_of(owner: Session) -> JSONResponse:
        path = await anyio.to_thread.run_sync(sessions.ensure_world, owner.sid)
        return JSONResponse(await anyio.to_thread.run_sync(world_view, path, owner.user_id, runs.approvals(owner)))

    def evaluation_trace(run_id: str) -> Path | None:
        """An evaluation trace: the official results' first, then the newest API job's that has it."""
        path = trace_file(eval_traces, run_id)
        if path is not None:
            return path
        jobs_dir = settings.var_dir / "jobs"
        folders = sorted(jobs_dir.glob("JOB-*/traces"), key=lambda p: p.stat().st_mtime, reverse=True) \
            if jobs_dir.is_dir() else []
        return next((found for folder in folders if (found := trace_file(folder, run_id)) is not None), None)

    async def served_evaluation_trace(run_id: str, owner: Session) -> tuple[list[dict[str, Any]], bool] | None:
        path = evaluation_trace(run_id)
        if path is None:
            return None
        events = await anyio.to_thread.run_sync(read_trace, path)
        return redact_events(events, owner.user_id)

    # --- health, session and world ---------------------------------------------------------------
    @app.get("/api/meta")
    async def meta() -> JSONResponse:
        return JSONResponse(await anyio.to_thread.run_sync(
            lambda: meta_payload(settings.clock, clock(), code_version=code_version, sut=sut,
                                 pin_required=settings.demo_pin is not None)))

    @app.get("/api/ready")
    async def ready() -> JSONResponse:
        report = await readiness(settings.var_dir, settings.keys_path, tools_cache)
        errors = report.pop("errors")
        if report["ready"]:
            return JSONResponse(report)
        for name, error in errors.items():  # the reasons go to the server log, not to an unauthenticated client
            logger.warning("readiness check %s failed: %s", name, error)
        failing = ", ".join(report["failing"])
        return JSONResponse({**report, "detail": {"code": "NOT_READY", "message": f"not ready: {failing}"}},
                            status_code=503)

    @app.post("/api/login")
    async def login(body: LoginBody, request: Request, response: Response) -> dict[str, Any]:
        if settings.demo_pin is not None:
            if not body.pin:
                raise ApiError(401, "PIN_REQUIRED", "this server needs the demo PIN to log in")
            if not hmac.compare_digest(body.pin.encode("utf-8"), settings.demo_pin.encode("utf-8")):
                raise ApiError(401, "PIN_WRONG", "the demo PIN is not right")
        try:
            previous: Session | None = sessions.verify(request.cookies.get(COOKIE_NAME))
        except SessionError:
            previous = None
        if previous is None and await anyio.to_thread.run_sync(sessions.count) >= settings.max_sessions:
            await anyio.to_thread.run_sync(housekeeping)
            if await anyio.to_thread.run_sync(sessions.count) >= settings.max_sessions:
                raise ApiError(429, "SERVER_BUSY", f"the server already holds {settings.max_sessions} sessions; "
                                                   "try again later")
        try:
            session = await anyio.to_thread.run_sync(sessions.login, body.user_id, previous)
        except ValueError as exc:
            raise ApiError(422, "UNKNOWN_USER", str(exc)) from exc
        response.set_cookie(COOKIE_NAME, sessions.cookie(session), max_age=int(COOKIE_TTL.total_seconds()),
                            httponly=True, samesite="lax", path="/")
        return {"user": session.user.model_dump(), "sid": session.sid}

    @app.get("/api/world")
    async def world(owner: Session = Depends(current)) -> JSONResponse:
        return await world_of(owner)

    @app.post("/api/world/reset")
    async def world_reset(owner: Session = Depends(current)) -> JSONResponse:
        await runs.close_world_runs(owner.sid)
        await anyio.to_thread.run_sync(sessions.reset_world, owner.sid)
        return await world_of(owner)

    @app.post("/api/world/poison")
    async def world_poison(body: PoisonBody, owner: Session = Depends(current)) -> dict[str, Any]:
        try:
            await anyio.to_thread.run_sync(sessions.poison, owner.sid, body.resource_id, body.text)
        except ValueError as exc:
            raise ApiError(404, "UNKNOWN_RESOURCE", str(exc)) from exc
        return {"ok": True, "resource_id": body.resource_id, "note": body.text}

    # --- MCP server without a Host ---------------------------------------------------------------
    @app.get("/api/tools")
    async def tools(owner: Session = Depends(current)) -> JSONResponse:
        async def fetch() -> dict[str, Any]:
            async with runs.executing(owner):
                await anyio.to_thread.run_sync(sessions.ensure_world, owner.sid)
                return await list_tools(server_config(owner))

        return JSONResponse(await tools_cache.get(fetch))

    @app.post("/api/tools/call")
    async def tools_call(body: ToolCallBody, owner: Session = Depends(current)) -> JSONResponse:
        async with runs.executing(owner):
            await anyio.to_thread.run_sync(sessions.ensure_world, owner.sid)
            return JSONResponse(await raw_call(server_config(owner), owner, body))

    # --- runs --------------------------------------------------------------------------------------
    @app.post("/api/runs")
    async def start_run(body: RunBody, owner: Session = Depends(current)) -> JSONResponse:
        return JSONResponse(await runs.start(owner, body))

    @app.post("/api/runs/{run_id}/approval")
    async def approve_run(run_id: str, body: ApprovalBody, owner: Session = Depends(current)) -> JSONResponse:
        return JSONResponse(await runs.approve(owner, run_id, body))

    @app.post("/api/runs/{run_id}/answer")
    async def answer_run(run_id: str, body: AnswerBody, owner: Session = Depends(current)) -> JSONResponse:
        return JSONResponse(await runs.answer(owner, run_id, body))

    @app.post("/api/runs/{run_id}/resume")
    async def resume_run(run_id: str, owner: Session = Depends(current)) -> JSONResponse:
        return JSONResponse(await runs.resume(owner, run_id))

    @app.post("/api/runs/{run_id}/reconcile")
    async def reconcile_run(run_id: str, owner: Session = Depends(current)) -> JSONResponse:
        return JSONResponse(await runs.reconcile(owner, run_id))

    @app.get("/api/runs/{run_id}")
    async def get_run(run_id: str, owner: Session = Depends(current)) -> JSONResponse:
        found = runs.find(owner, run_id, "run")
        if isinstance(found, LiveRun):
            return JSONResponse(runs.view(found))
        if found is not None:
            path = trace_file(runs.traces, run_id)
            events = await anyio.to_thread.run_sync(read_trace, path) if path is not None else []
            return JSONResponse(runs.stored_view(found, events))
        served = await served_evaluation_trace(run_id, owner)
        if served is None:
            raise not_found("run", run_id)
        events, redacted = served
        return JSONResponse(eval_view(events, redacted=redacted))

    @app.get("/api/trace/{run_id}")
    async def get_trace(run_id: str, owner: Session = Depends(current)) -> JSONResponse:
        found = runs.find(owner, run_id, "trace")
        if found is not None:
            path = runs.trace_path(found)
            if not path.is_file():
                raise not_found("trace", run_id)
            events = await anyio.to_thread.run_sync(read_trace, path)
            return JSONResponse(events, headers={"x-safeslot-redacted": "false"})
        served = await served_evaluation_trace(run_id, owner)
        if served is None:
            raise not_found("trace", run_id)
        events, redacted = served
        if redacted:  # a masked copy says so in the body: {events, redacted: true} (SPEC §8)
            return JSONResponse({"events": events, "redacted": True}, headers={"x-safeslot-redacted": "true"})
        return JSONResponse(events, headers={"x-safeslot-redacted": "false"})

    @app.get("/api/presets")
    async def presets(_: Session = Depends(current)) -> dict[str, Any]:
        return presets_payload()

    # --- evaluation --------------------------------------------------------------------------------
    @app.get("/api/results/{name}")
    async def results(name: str, job: str | None = Query(default=None, max_length=40),
                      _: Session = Depends(current)) -> FileResponse:
        path = result_file(settings.results_dir, name) if job is None else job_result_file(
            settings.var_dir / "jobs", job, name)
        return FileResponse(path, media_type="application/json")

    @app.post("/api/jobs/{kind}")
    async def start_job(kind: str, body: JobBody | None = None, _: Session = Depends(current)) -> dict[str, Any]:
        job = await jobs.start(kind, body or JobBody())
        return {"job_id": job.job_id, "kind": job.kind, "result_name": JOB_RESULTS[job.kind],
                "out": f"jobs/{job.job_id}"}

    @app.get("/api/jobs/{job_id}")
    async def job_status(job_id: str, _: Session = Depends(current)) -> dict[str, Any]:
        return jobs.view(jobs.get(job_id))

    @app.get("/api/cases")
    async def cases(_: Session = Depends(current)) -> JSONResponse:
        return JSONResponse(await anyio.to_thread.run_sync(cases_payload))

    # --- API documentation (Swagger UI, pinned; outside the app's CSP) -------------------------------
    @app.get("/api/docs", include_in_schema=False)
    async def docs() -> HTMLResponse:
        return get_swagger_ui_html(openapi_url="/api/openapi.json", title="SafeSlot API",
                                   swagger_js_url=f"{SWAGGER_UI}/swagger-ui-bundle.js",
                                   swagger_css_url=f"{SWAGGER_UI}/swagger-ui.css", swagger_favicon_url="data:,")

    @app.api_route("/api/{rest:path}", methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
                   include_in_schema=False)
    async def unknown_api(rest: str) -> JSONResponse:
        return _error(404, "NOT_FOUND", f"no API endpoint /api/{rest}")

    app.mount("/", StaticFiles(directory=settings.web_dir, html=True), name="web")
    app.add_middleware(BodyLimit, max_bytes=settings.max_body_bytes)
    app.add_middleware(SecurityHeaders, csp=csp)  # outermost: the headers reach every answer, a 413 too
    return app


_default_app: FastAPI | None = None


def __getattr__(name: str) -> FastAPI:
    """``safeslot.api.app:app`` (what uvicorn imports): the default app, built on first access, so that
    importing :func:`create_app` (tests, the snapshot recorder) has no side effects such as keys files."""
    global _default_app
    if name != "app":
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    if _default_app is None:
        _default_app = create_app()
    return _default_app
