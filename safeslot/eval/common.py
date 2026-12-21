"""Shared helpers for every evaluation producer (SPEC §10 and §12).

Every results file carries the same ``meta`` block, every ratio is a ``{k, n}`` pair, every file
is written atomically, and long jobs report progress as JSON lines (SPEC §10 "CLI contract").
Case loading enforces the frozen-set discipline: a missing ``frozen.jsonl`` means "sealed, not run",
a present one must match the pre-registered hash in ``FROZEN.sha256``.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import tempfile
from collections.abc import Iterable
from datetime import datetime
from importlib.metadata import version as _pkg_version
from pathlib import Path
from typing import Any, Literal, TypedDict

from safeslot import system_version
from safeslot.config import CASES, FIXED_NOW, RESULTS, TZ
from safeslot.domain.rag import corpus_hash
from safeslot.domain.seed import build_seed

__all__ = [
    "DEV_CASES",
    "FROZEN_CASES",
    "FROZEN_NOT_RELEASED",
    "FROZEN_SHA_FILE",
    "LATEST",
    "PROTOCOL_VERSION",
    "FrozenHashMismatch",
    "Progress",
    "Ratio",
    "build_meta",
    "load_cases",
    "preregistered_frozen_sha",
    "ratio",
    "read_jsonl",
    "sha256_file",
    "write_json_atomic",
]

DEV_CASES = CASES / "dev.jsonl"
FROZEN_CASES = CASES / "frozen.jsonl"
FROZEN_SHA_FILE = CASES / "FROZEN.sha256"
LATEST = RESULTS / "latest"
PROTOCOL_VERSION = "2026-07-28"  # MCP protocol of mcp==2.3.0 (lecture W10)
FROZEN_NOT_RELEASED = "frozen set sealed — not yet released"

Split = Literal["dev", "frozen", "all"]


class Ratio(TypedDict):
    """A numerator/denominator pair; the UI computes the percentage (SPEC §12)."""

    k: int
    n: int


class FrozenHashMismatch(RuntimeError):
    """``frozen.jsonl`` exists but does not match the pre-registered ``FROZEN.sha256``."""


def ratio(k: int, n: int) -> Ratio:
    """Return ``{"k": k, "n": n}`` after checking ``0 <= k <= n``."""
    if not 0 <= k <= n:
        raise ValueError(f"invalid ratio {k}/{n}")
    return {"k": int(k), "n": int(n)}


def sha256_file(path: Path) -> str | None:
    """sha256 hex digest of a file's bytes, or ``None`` if the file does not exist."""
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except FileNotFoundError:
        return None


def preregistered_frozen_sha() -> str:
    """The hash written at freeze time (first token of ``FROZEN.sha256``)."""
    return FROZEN_SHA_FILE.read_text(encoding="utf-8").split()[0]


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    """Parse a JSON-lines file, skipping blank lines."""
    with path.open(encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def load_cases(split: Split = "all") -> tuple[list[dict[str, Any]], dict[str, str]]:
    """Load evaluation cases for ``split``.

    Returns ``(cases, not_run)`` where ``not_run`` maps a split name to the reason it was skipped.
    A missing frozen file is not an error (the set is still sealed); a present one whose hash
    differs from the pre-registration raises :class:`FrozenHashMismatch`.
    """
    cases: list[dict[str, Any]] = []
    not_run: dict[str, str] = {}
    if split in ("dev", "all"):
        cases.extend(read_jsonl(DEV_CASES))
    if split in ("frozen", "all"):
        actual = sha256_file(FROZEN_CASES)
        if actual is None:
            not_run["frozen"] = FROZEN_NOT_RELEASED
        elif actual != preregistered_frozen_sha():
            raise FrozenHashMismatch(
                f"frozen.jsonl sha256 {actual} != pre-registered {preregistered_frozen_sha()}"
            )
        else:
            cases.extend(read_jsonl(FROZEN_CASES))
    return cases, not_run


def build_meta(*, planner: str, transport: str, label_ko: str) -> dict[str, Any]:
    """The ``meta`` block every results file carries (SPEC §12)."""
    return {
        "generated_at": datetime.now(TZ).isoformat(timespec="seconds"),
        "system_version": system_version(),
        "python": platform.python_version(),
        "mcp_sdk": _pkg_version("mcp"),
        "protocol_version": PROTOCOL_VERSION,
        "corpus_hash": corpus_hash(build_seed().rules),
        "cases_sha": {"dev": sha256_file(DEV_CASES), "frozen": sha256_file(FROZEN_CASES)},
        "fixed_now": FIXED_NOW.isoformat(),
        "planner": planner,
        "transport": transport,
        "label_ko": label_ko,
    }


def write_json_atomic(path: Path, data: Any) -> Path:
    """Write ``data`` as UTF-8 JSON via a temp file + rename, so readers never see half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=1)
            handle.write("\n")
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    return path


class Progress:
    """Appends progress JSON lines to ``path`` (or does nothing when ``path`` is ``None``)."""

    def __init__(self, path: Path | None, kind: str) -> None:
        self.path = path
        self.kind = kind

    def _emit(self, record: dict[str, Any]) -> None:
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")

    def step(self, done: int, total: int, msg_ko: str) -> None:
        """Report that ``done`` of ``total`` units are finished."""
        self._emit(
            {
                "t": datetime.now(TZ).isoformat(timespec="seconds"),
                "kind": self.kind,
                "done": done,
                "total": total,
                "msg_ko": msg_ko,
            }
        )

    def finish(self, done: int, total: int, status: Literal["ok", "error"], result: str | None) -> None:
        """Write the final line (``status`` ok/error and the produced file name)."""
        self._emit({"kind": self.kind, "done": done, "total": total, "status": status, "result": result})

    def track(self, items: Iterable[Any], total: int, msg_ko: str) -> Iterable[Any]:
        """Yield ``items`` while reporting one step per item."""
        for index, item in enumerate(items, start=1):
            yield item
            self.step(index, total, msg_ko)
