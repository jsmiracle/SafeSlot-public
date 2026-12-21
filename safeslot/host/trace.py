"""Typed trace events (SPEC section 7, lecture W4 p.15 trace fields and W4 event names).

A trace is an event record, not a thought transcript (W4 p.15): every event carries the W4 trace
fields that apply to it, tokens are stored only as a redacted prefix (first 10 characters + "…"),
and the run's counters can be rebuilt from the events alone (MR p.10 "trace consistency"):

* decisions (D)  = number of ``decision_proposed`` events
* logical calls (C) = number of ``call_proposed`` events (runtime-initiated reads included)
* attempts (A)   = number of ``attempt_started`` events (timeouts and failures included)
"""

from __future__ import annotations

import json
import time
from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from safeslot.config import META_APPROVAL, META_SESSION

__all__ = [
    "EVENT_NAMES",
    "EventName",
    "TraceCounters",
    "TraceEvent",
    "TraceRecorder",
    "reconstruct",
    "redact",
    "redact_meta",
]

EventName = Literal[
    # W4 executor events
    "call_proposed", "call_rejected", "cached_outcome", "attempt_started", "attempt_ended", "retry_scheduled",
    "write_reconciled", "write_unresolved",
    # SafeSlot events
    "run_started", "decision_proposed", "validation", "approval_requested", "approval_granted", "approval_rejected",
    "mcp_request", "mcp_response", "evidence_added", "state_changed", "run_status", "final",
]
EVENT_NAMES: tuple[str, ...] = EventName.__args__  # type: ignore[attr-defined]
_TOKEN_KEYS = (META_SESSION, META_APPROVAL)
_PREFIX = 10


def redact(token: str) -> str:
    """First 10 characters + "…": enough to correlate, never enough to replay (W12)."""
    return token if len(token) <= _PREFIX + 1 and token.endswith("…") else token[:_PREFIX] + "…"


def redact_meta(meta: Mapping[str, Any]) -> dict[str, Any]:
    """Copy of an MCP ``_meta`` with the session and approval tokens redacted."""
    return {key: redact(value) if key in _TOKEN_KEYS and isinstance(value, str) else value
            for key, value in meta.items()}


def _scrub(value: Any) -> Any:
    """Redact tokens wherever an ``_meta`` mapping appears inside event data."""
    if isinstance(value, Mapping):
        return {key: redact_meta(item) if key == "_meta" and isinstance(item, Mapping) else _scrub(item)
                for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_scrub(item) for item in value]
    return value


class TraceEvent(BaseModel):
    """One event: ``{seq, t_ms, event, run_id, <W4 trace fields>?, data}``."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    seq: int
    t_ms: float
    event: EventName
    run_id: str
    decision_id: str | None = None
    call_id: str | None = None
    parent_call_id: str | None = None
    attempt_id: str | None = None
    attempt_total: int | None = None
    initiator: Literal["model", "runtime"] | None = None
    tool_name: str | None = None
    tool_version: str | None = None
    status: str | None = None
    error: str | None = None
    latency_ms: float | None = None
    wait_s: float | None = None
    data: dict[str, Any] = {}


class TraceRecorder:
    """Appends events to a run's trace list (``RuntimeState.trace``) with sequence and run-relative time."""

    def __init__(self, run_id: str, events: list[TraceEvent], clock: Callable[[], float] = time.perf_counter) -> None:
        self.run_id = run_id
        self.events = events
        self._clock = clock
        self._origin = clock()

    def emit(self, event: EventName, *, data: Mapping[str, Any] | None = None, **fields: Any) -> TraceEvent:
        """Record ``event``; ``fields`` are W4 trace fields, ``data`` is scrubbed of tokens."""
        record = TraceEvent(
            seq=len(self.events) + 1,
            t_ms=round((self._clock() - self._origin) * 1000, 3),
            event=event,
            run_id=self.run_id,
            data=_scrub(dict(data or {})),
            **fields,
        )
        self.events.append(record)
        return record

    def to_jsonl(self) -> str:
        """One JSON object per line (UTF-8 text, Korean kept as is)."""
        return "".join(json.dumps(e.model_dump(mode="json", exclude_none=True), ensure_ascii=False) + "\n"
                       for e in self.events)

    def write(self, path: str | Path) -> Path:
        """Write the JSONL trace to ``path`` (parents created)."""
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(self.to_jsonl(), encoding="utf-8")
        return target


@dataclass(frozen=True)
class TraceCounters:
    """Counters rebuilt from events alone (MR p.10 trace consistency)."""

    decisions: int
    logical_calls: int
    tool_attempts: int
    retries: int
    evidence: tuple[str, ...]
    status: str | None
    outcome: str | None
    attempts_by_call: dict[str, int] = field(default_factory=dict)


def reconstruct(events: Iterable[TraceEvent | Mapping[str, Any]]) -> TraceCounters:
    """Rebuild D/C/A, retries, evidence ids and the final run status from a trace (objects or JSON)."""
    rows = [e.model_dump() if isinstance(e, TraceEvent) else dict(e) for e in events]
    names = Counter(row["event"] for row in rows)
    statuses = [row for row in rows if row["event"] == "run_status"]
    last = statuses[-1] if statuses else None
    attempts = Counter(row["call_id"] for row in rows if row["event"] == "attempt_started")
    return TraceCounters(
        decisions=names["decision_proposed"],
        logical_calls=names["call_proposed"],
        tool_attempts=names["attempt_started"],
        retries=names["retry_scheduled"],
        evidence=tuple(row["data"]["evidence_id"] for row in rows if row["event"] == "evidence_added"),
        status=last["status"] if last else None,
        outcome=(last.get("data") or {}).get("outcome") if last else None,
        attempts_by_call=dict(attempts),
    )
