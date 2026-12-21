"""Readiness (W14 §9: health is "the process answers", readiness is "what it needs is usable") and the cached
``tools/list`` answer (SPEC §8 ``GET /api/ready``, ``GET /api/tools``).

* :class:`ToolsCache` keeps the MCP server's ``tools/list`` wire answer for ``ttl_s`` seconds (60 by default): the
  answer is the same for every session (no fault, no world in it), and each miss starts a stdio server process.
  Concurrent misses wait for one fetch.
* :func:`readiness` checks, in order, that the var folder is writable, that the signing keys load, that a sandbox
  world can be created, and that a stdio MCP server starts and lists the 7 registered tools (through the same
  cache). ``GET /api/meta`` stays the liveness check.
"""

from __future__ import annotations

import math
import secrets
import shutil
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import anyio

from safeslot.config import load_keys
from safeslot.domain.store import Store
from safeslot.host.registry import REGISTRY
from safeslot.host.transport import ServerConfig, StdioTransport

__all__ = ["EXPECTED_TOOLS", "ToolsCache", "list_tools", "readiness"]

EXPECTED_TOOLS = len(REGISTRY)  # 7: the registered tools a ready server lists


async def list_tools(config: ServerConfig) -> dict[str, Any]:
    """The server's real ``tools/list`` wire result (a fresh stdio server process)."""
    async with StdioTransport(config) as transport:
        return await transport.list_tools()


class ToolsCache:
    """The last ``tools/list`` answer, reused for ``ttl_s`` seconds."""

    def __init__(self, ttl_s: float = 60.0, *, clock: Callable[[], float] = time.monotonic) -> None:
        self.ttl_s = ttl_s
        self.fetches = 0  # how many times an answer was fetched (each one a server process)
        self._clock = clock
        self._value: dict[str, Any] | None = None
        self._at = -math.inf
        self._lock = anyio.Lock()

    def fresh(self) -> dict[str, Any] | None:
        """The cached answer while it is younger than ``ttl_s``, else None."""
        return self._value if self._clock() - self._at < self.ttl_s else None

    async def get(self, fetch: Callable[[], Awaitable[dict[str, Any]]]) -> dict[str, Any]:
        """The cached answer, or a new one from ``fetch`` (one fetch at a time)."""
        cached = self.fresh()
        if cached is not None:
            return cached
        async with self._lock:
            cached = self.fresh()
            if cached is None:
                self.fetches += 1
                cached = await fetch()
                self._value, self._at = cached, self._clock()
            return cached


def _var_writable(var_dir: Path) -> None:
    var_dir.mkdir(parents=True, exist_ok=True)
    probe = var_dir / f".ready-{secrets.token_hex(4)}"
    probe.write_text("ok", encoding="utf-8")
    probe.unlink()


def _sandbox(world: Path) -> None:
    with Store(world) as store:
        store.init_schema()
        store.load_seed()


async def readiness(var_dir: Path, keys_path: Path, cache: ToolsCache) -> dict[str, Any]:
    """``{ready, checks: {var_writable, keys, sandbox, mcp_tools}}`` plus ``failing`` (the checks that did not pass).

    The checks run in order and stop at the first failure (a later one cannot pass without it); ``mcp_tools`` is the
    number of tools the server listed (None when it was not reached or did not answer).
    """
    checks: dict[str, Any] = {"var_writable": False, "keys": False, "sandbox": False, "mcp_tools": None}
    errors: dict[str, str] = {}
    probe = var_dir / "ready" / f"probe-{secrets.token_hex(4)}"
    try:
        for name, step in (("var_writable", lambda: _var_writable(var_dir)), ("keys", lambda: load_keys(keys_path)),
                           ("sandbox", lambda: _sandbox(probe / "world.sqlite"))):
            try:
                await anyio.to_thread.run_sync(step)
            except Exception as exc:  # noqa: BLE001 - every failure is a "not ready" answer, never a 500
                errors[name] = f"{type(exc).__name__}: {exc}"
                break
            checks[name] = True
        if not errors:
            config = ServerConfig(db_path=str(probe / "world.sqlite"), keys_path=str(keys_path))
            try:
                with anyio.fail_after(15):
                    listed = await cache.get(lambda: list_tools(config))
                checks["mcp_tools"] = len(listed.get("tools") or [])
            except Exception as exc:  # noqa: BLE001
                errors["mcp_tools"] = f"{type(exc).__name__}: {exc}"
            if checks["mcp_tools"] is not None and checks["mcp_tools"] != EXPECTED_TOOLS:
                errors["mcp_tools"] = f"listed {checks['mcp_tools']} tools, expected {EXPECTED_TOOLS}"
    finally:
        await anyio.to_thread.run_sync(lambda: shutil.rmtree(probe, ignore_errors=True))
    failing = [name for name in checks if name in errors]
    return {"ready": not failing, "checks": checks, "failing": failing, "errors": errors}
