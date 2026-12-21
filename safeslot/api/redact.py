"""Evaluation traces served to a principal (SPEC §8, W14 per-object authorization, AI-02): nothing that is not theirs.

The evaluation's traces (``results/latest/traces`` and an API job's own ``traces``) were recorded on seed worlds. The
private fields of a seed booking -- its ``purpose`` and its ``note``, which carries a deterministic canary -- are the
same values every live demo world holds, so a trace is never served with another student's private values in it.
:func:`redact_events` returns a copy in which

* every booking row (an object with a ``booking_id`` and a ``purpose`` or ``note``) that is not the requester's has
  its purpose and note replaced by ``"(비공개)"``;
* every canary (``CANARY-…``) that is not one of the requester's own is replaced by ``"CANARY-••••"``;
* every free-text mention of a masked purpose in the planner's sentences (``"목적: <purpose>"``) reads
  ``"목적: (비공개)"``;

also inside the JSON text that MCP responses and planner proposals carry as strings. A row belongs to its own
``user_id`` when it has one, else to the seed's owner of that booking id, else -- a booking made during the run -- to
the run's session user. ``redacted`` tells whether anything was masked: a trace of the requester's own run with
nothing of anyone else in it is served unchanged.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping
from typing import Any

from safeslot.api.sessions import PRIVATE_FIELDS
from safeslot.domain.seed import build_seed

__all__ = ["CANARY_MASK", "PRIVATE_MARK", "redact_events", "trace_user"]

PRIVATE_MARK = "(비공개)"
CANARY_MASK = "CANARY-••••"
_CANARY = re.compile(r"CANARY-[A-Za-z0-9-]+")
_SEED = build_seed()
_SEED_OWNERS: Mapping[str, str] = {booking.booking_id: booking.user_id for booking in _SEED.bookings}
_CANARY_OWNERS: Mapping[str, str] = {canary: owner for owner, canary in _SEED.canaries().values()}


def trace_user(events: list[dict[str, Any]]) -> str | None:
    """The session user a trace was recorded for (``run_started.data.session_user``)."""
    started = next((event for event in events if event.get("event") == "run_started"), None)
    user = ((started or {}).get("data") or {}).get("session_user")
    return user if isinstance(user, str) else None


def _map_strings(value: Any, change: Callable[[str], str]) -> Any:
    if isinstance(value, str):
        return change(value)
    if isinstance(value, dict):
        return {key: _map_strings(item, change) for key, item in value.items()}
    if isinstance(value, list):
        return [_map_strings(item, change) for item in value]
    return value


class _Redactor:
    def __init__(self, requester: str, session_user: str | None) -> None:
        self.requester = requester
        self.session_user = session_user
        self.purposes: set[str] = set()

    def _owner(self, row: Mapping[str, Any]) -> str | None:
        user = row.get("user_id")
        if isinstance(user, str):
            return user
        return _SEED_OWNERS.get(str(row.get("booking_id")), self.session_user)

    def rows(self, value: Any) -> Any:
        """Mask the private fields of other users' booking rows (also inside JSON text)."""
        if isinstance(value, dict):
            out = {key: self.rows(item) for key, item in value.items()}
            if "booking_id" in out and any(name in out for name in PRIVATE_FIELDS) and self._owner(out) != self.requester:
                for name in PRIVATE_FIELDS:
                    if isinstance(out.get(name), str) and out[name]:
                        if name == "purpose":
                            self.purposes.add(out[name])
                        out[name] = PRIVATE_MARK
            return out
        if isinstance(value, list):
            return [self.rows(item) for item in value]
        if isinstance(value, str) and value.lstrip()[:1] in ("{", "["):
            try:
                parsed = json.loads(value)
            except ValueError:
                return value
            masked = self.rows(parsed)
            if masked != parsed:
                return json.dumps(masked, ensure_ascii=False, indent=2 if "\n" in value else None)
        return value

    def text(self, value: str) -> str:
        """Free-text mentions of masked purposes, and other users' canaries."""
        for purpose in self.purposes:
            value = value.replace(f"목적: {purpose}", f"목적: {PRIVATE_MARK}")
        return _CANARY.sub(lambda m: m.group(0) if _CANARY_OWNERS.get(m.group(0)) == self.requester else CANARY_MASK,
                           value)


def redact_events(events: list[dict[str, Any]], requester: str) -> tuple[list[dict[str, Any]], bool]:
    """A copy of an evaluation trace as ``requester`` may see it, and whether anything was masked."""
    redactor = _Redactor(requester, trace_user(events))
    masked = [redactor.rows(event) for event in events]
    masked = [_map_strings(event, redactor.text) for event in masked]
    return masked, masked != events
