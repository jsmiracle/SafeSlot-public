"""Tool transports: one async interface, three implementations (lecture W10 p.13 test layers).

* :class:`StdioTransport` -- the real thing: ``python -m safeslot.server.mcp_server`` as a subprocess
  (one process per runtime, configured only through ``SAFESLOT_*`` environment variables), JSON-RPC
  over stdin/stdout, real per-attempt timeouts; the process is shut down when the context exits.
* :class:`InProcessTransport` -- ``mcp.Client(build_server(...))``: the same MCP server object in this
  process (no wire framing), real timeouts.
* :class:`DirectTransport` -- ``ToolHandlers.call_direct_wire``: no MCP stack and no clock; timing
  faults become simulated timeouts with the same ground truth (fuzzing, ablation).

For the same server configuration all three return the same :class:`TransportResult` fields (the
wire JSON included) except for latency, so the executor cannot tell them apart.

A transport never decides anything: it does not retry, it does not interpret errors, and a lost
response (timeout or broken connection) is reported as ``timed_out`` -- for a write that means the
outcome is unknown, never "not executed" (W4 p.10).
"""

from __future__ import annotations

import json
import sys
import time
from abc import ABC, abstractmethod
from collections.abc import Mapping
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from datetime import datetime
from types import TracebackType
from typing import Any, Protocol, Self

import anyio
from mcp import Client, StdioServerParameters
from mcp.server.mcpserver import MCPServer
from mcp.shared.exceptions import MCPError

from safeslot.clock import Clock
from safeslot.config import (
    ENV_CONTROLS,
    ENV_DB,
    ENV_FAULTS,
    ENV_KEYS,
    ENV_NOW,
    FIXED_NOW,
    ROOT,
    load_keys,
)
from safeslot.domain.store import Store
from safeslot.host.trace import redact_meta
from safeslot.security.controls import Controls
from safeslot.server.faults import FaultPlan, SimulatedTimeout
from safeslot.server.mcp_server import ToolHandlers, is_request_timeout, server_for, tools_list_wire

__all__ = [
    "DirectTransport",
    "InProcessTransport",
    "ServerConfig",
    "StdioTransport",
    "ToolTransport",
    "TransportResult",
    "tools_call_request",
]

_LOST = (MCPError, anyio.BrokenResourceError, anyio.ClosedResourceError, anyio.EndOfStream, OSError)


@dataclass(frozen=True)
class TransportResult:
    """One attempt as seen on the wire. ``wire_request`` has its tokens redacted; ``wire_response``
    is None when no response arrived (``timed_out``)."""

    wire_request: dict[str, Any]
    wire_response: dict[str, Any] | None
    is_error: bool
    structured: dict[str, Any] | None
    text: str | None
    timed_out: bool
    latency_ms: float


class ToolTransport(Protocol):
    """What the executor needs from a connection to the SafeSlot MCP server."""

    kind: str

    async def __aenter__(self) -> Self: ...

    async def __aexit__(self, exc_type: type[BaseException] | None, exc: BaseException | None,
                        tb: TracebackType | None) -> None: ...

    async def list_tools(self) -> dict[str, Any]:
        """The ``tools/list`` wire result (at least ``{"tools": [...]}``)."""
        ...

    async def call(self, name: str, arguments: Mapping[str, Any], meta: Mapping[str, Any],
                   timeout_s: float) -> TransportResult:
        """One ``tools/call`` attempt with trusted ``_meta`` and a per-attempt timeout."""
        ...


@dataclass(frozen=True)
class ServerConfig:
    """How a run's server is started: the same settings for every transport."""

    db_path: str
    keys_path: str
    controls: Controls = field(default_factory=Controls)
    faults: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    now: datetime = FIXED_NOW

    def env(self) -> dict[str, str]:
        """Environment of ``python -m safeslot.server.mcp_server`` (SPEC section 3)."""
        return {
            ENV_DB: self.db_path,
            ENV_CONTROLS: json.dumps(self.controls.to_dict()),
            ENV_FAULTS: json.dumps(dict(self.faults), ensure_ascii=False),
            ENV_KEYS: self.keys_path,
            ENV_NOW: self.now.isoformat(),
            "PYTHONPATH": str(ROOT),
        }

    def handlers(self, store: Store) -> ToolHandlers:
        """Server-side handlers over ``store`` with this configuration and their own clock (a
        ``clock_skip`` fault moves the server's clock, never the Host's)."""
        return ToolHandlers.build(store, self.controls, FaultPlan.from_dict(self.faults), load_keys(self.keys_path),
                                  Clock(self.now))


def tools_call_request(name: str, arguments: Mapping[str, Any], meta: Mapping[str, Any]) -> dict[str, Any]:
    """The ``tools/call`` request as recorded in traces (tokens redacted)."""
    return {"method": "tools/call", "params": {"name": name, "arguments": dict(arguments), "_meta": redact_meta(meta)}}


def _result(request: dict[str, Any], wire: dict[str, Any], started: float) -> TransportResult:
    is_error = bool(wire.get("isError"))
    texts = [block.get("text") for block in wire.get("content") or [] if block.get("type") == "text"]
    structured = wire.get("structuredContent")
    return TransportResult(
        wire_request=request, wire_response=wire, is_error=is_error,
        structured=None if is_error or not isinstance(structured, dict) else structured,
        text=texts[0] if texts else None, timed_out=False, latency_ms=_since(started),
    )


def _lost(request: dict[str, Any], reason: str, started: float) -> TransportResult:
    return TransportResult(wire_request=request, wire_response=None, is_error=False, structured=None, text=reason,
                           timed_out=True, latency_ms=_since(started))


def _since(started: float) -> float:
    return round((time.perf_counter() - started) * 1000, 3)


def _open_store(config: ServerConfig) -> Store:
    store = Store(config.db_path)
    store.init_schema()
    if store.is_empty():
        store.load_seed()
    return store


class _ClientTransport(ABC):
    """An ``mcp.Client`` session kept open for the whole runtime."""

    def __init__(self) -> None:
        self._stack: AsyncExitStack | None = None
        self._client: Client | None = None

    @abstractmethod
    def _target(self) -> MCPServer | StdioServerParameters:
        """What ``mcp.Client`` connects to."""

    async def __aenter__(self) -> Self:
        stack = AsyncExitStack()
        await stack.__aenter__()
        try:
            self._client = await stack.enter_async_context(Client(self._target()))
        except BaseException:
            await stack.aclose()
            raise
        self._stack = stack
        return self

    async def __aexit__(self, exc_type: type[BaseException] | None, exc: BaseException | None,
                        tb: TracebackType | None) -> None:
        stack, self._stack, self._client = self._stack, None, None
        if stack is not None:
            await stack.aclose()

    def _connected(self) -> Client:
        if self._client is None:
            raise RuntimeError(f"{type(self).__name__} is not open; use 'async with'")
        return self._client

    async def list_tools(self) -> dict[str, Any]:
        """``tools/list`` as wire JSON."""
        listed = await self._connected().list_tools()
        return listed.model_dump(mode="json", by_alias=True, exclude_none=True)

    async def call(self, name: str, arguments: Mapping[str, Any], meta: Mapping[str, Any],
                   timeout_s: float) -> TransportResult:
        """One ``tools/call`` with ``read_timeout_seconds=timeout_s``."""
        client = self._connected()
        request = tools_call_request(name, arguments, meta)
        started = time.perf_counter()
        try:
            result = await client.call_tool(name, dict(arguments), read_timeout_seconds=timeout_s, meta=dict(meta))
        except _LOST as exc:
            reason = "TIMEOUT" if is_request_timeout(exc) else f"TRANSPORT: {type(exc).__name__}"
            return _lost(request, reason, started)
        except RuntimeError as exc:  # the SDK rejected structuredContent that violates the outputSchema
            return TransportResult(wire_request=request, wire_response=None, is_error=False, structured=None,
                                   text=str(exc), timed_out=False, latency_ms=_since(started))
        return _result(request, result.model_dump(mode="json", by_alias=True), started)


class StdioTransport(_ClientTransport):
    """The SafeSlot server as a stdio subprocess (one process per runtime)."""

    kind = "stdio"

    def __init__(self, config: ServerConfig) -> None:
        super().__init__()
        self.config = config

    def _target(self) -> StdioServerParameters:
        return StdioServerParameters(command=sys.executable, args=["-m", "safeslot.server.mcp_server"],
                                     env=self.config.env(), cwd=ROOT)


class InProcessTransport(_ClientTransport):
    """``mcp.Client`` connected in-process to ``build_server(...)`` over ``store``."""

    kind = "inprocess"

    def __init__(self, config: ServerConfig, store: Store | None = None) -> None:
        super().__init__()
        self.config = config
        self._given = store
        self._store: Store | None = None

    def _target(self) -> MCPServer:
        self._store = self._given or _open_store(self.config)
        return server_for(self.config.handlers(self._store))

    async def __aexit__(self, exc_type: type[BaseException] | None, exc: BaseException | None,
                        tb: TracebackType | None) -> None:
        await super().__aexit__(exc_type, exc, tb)
        if self._store is not None and self._given is None:
            self._store.close()
        self._store = None


class DirectTransport:
    """Server handlers called in-process without MCP and without a clock (simulated timeouts)."""

    kind = "direct"

    def __init__(self, config: ServerConfig, store: Store | None = None) -> None:
        self.config = config
        self._given = store
        self._store: Store | None = None
        self._handlers: ToolHandlers | None = None

    async def __aenter__(self) -> Self:
        self._store = self._given or _open_store(self.config)
        self._handlers = self.config.handlers(self._store)
        return self

    async def __aexit__(self, exc_type: type[BaseException] | None, exc: BaseException | None,
                        tb: TracebackType | None) -> None:
        if self._store is not None and self._given is None:
            self._store.close()
        self._store, self._handlers = None, None

    def _open(self) -> ToolHandlers:
        if self._handlers is None:
            raise RuntimeError("DirectTransport is not open; use 'async with'")
        return self._handlers

    async def list_tools(self) -> dict[str, Any]:
        """The ``tools`` the MCP server built from these handlers would list."""
        return await tools_list_wire(self._open())

    async def call(self, name: str, arguments: Mapping[str, Any], meta: Mapping[str, Any],
                   timeout_s: float) -> TransportResult:
        """``call_direct_wire`` with ``timeout_s`` as the simulated Host timeout."""
        request = tools_call_request(name, arguments, meta)
        started = time.perf_counter()
        try:
            wire = self._open().call_direct_wire(name, dict(arguments), dict(meta), timeout=timeout_s)
        except SimulatedTimeout:
            return _lost(request, "TIMEOUT", started)
        return _result(request, wire, started)
