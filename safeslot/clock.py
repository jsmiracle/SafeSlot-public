"""Simulated clock. All runs use the fixed instant ``FIXED_NOW`` ("시뮬레이션 시각") by default,
so rule checks (R-03 horizon, R-07 cancel cut-off) and token expiry are reproducible."""

from __future__ import annotations

import os
from collections.abc import Mapping
from datetime import date, datetime, timedelta

from safeslot.config import ENV_NOW, FIXED_NOW, TZ

__all__ = ["Clock", "parse_datetime"]


def parse_datetime(text: str) -> datetime:
    """Parse an ISO-8601 timestamp; a naive value is interpreted in Asia/Seoul."""
    value = datetime.fromisoformat(text.strip())
    return value.replace(tzinfo=TZ) if value.tzinfo is None else value.astimezone(TZ)


class Clock:
    """A settable clock. ``Clock()`` is frozen at ``FIXED_NOW``; tests may ``advance`` it."""

    def __init__(self, now: datetime | None = None) -> None:
        self._now = self._normalise(now or FIXED_NOW)

    @staticmethod
    def _normalise(value: datetime) -> datetime:
        return value.replace(tzinfo=TZ) if value.tzinfo is None else value.astimezone(TZ)

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Clock:
        """Clock at ``SAFESLOT_NOW`` (ISO) if set, else at ``FIXED_NOW``."""
        raw = (env if env is not None else os.environ).get(ENV_NOW)
        return cls(parse_datetime(raw) if raw else None)

    def now(self) -> datetime:
        """Current simulated time (timezone-aware, Asia/Seoul)."""
        return self._now

    def today(self) -> date:
        """Current simulated date in Asia/Seoul."""
        return self._now.date()

    def set(self, now: datetime) -> None:
        """Jump to ``now``."""
        self._now = self._normalise(now)

    def advance(self, delta: timedelta) -> datetime:
        """Move forward by ``delta`` and return the new time."""
        self._now = self._now + delta
        return self._now

    def __repr__(self) -> str:
        return f"Clock({self._now.isoformat()})"
