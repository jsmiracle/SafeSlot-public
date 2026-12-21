"""Run records and the access audit (SPEC §8, W14 "영속 상태와 재시작 후의 일관성"): what the API keeps on disk so
that a run outlives the process that started it.

* :class:`RunRecords` keeps one JSON file per run, ``<var>/runs/<run_id>.json``, written atomically when the run
  starts and again at every settle or close (raw tool calls are not runs and have none). A record holds the owner,
  the request body, the run's instant and clock, the code version, the status, the pending approval card (content and
  hash, never a token), the approval ledger rows, the clarification answers given, an unresolved write's operation id,
  and the resume / reconcile links. After a restart the app reads them back: a run that was still waiting for its
  human is closed as ``restart`` (nothing executes), its owner can read it and resume it.
* The owner is ``{sid_hash, user_id, sid_digest}``: ``sid_hash`` (the first 16 hex digits of sha256(sid)) names the
  session in records and in the audit log; ownership is checked against ``sid_digest`` (the whole sha256) with a
  constant-time comparison. The session id itself is never written here.
* :class:`AuditLog` appends one JSON line per refused access -- a run, trace, approval, answer, resume or reconcile
  request for a run that exists but belongs to another session or principal -- to ``<var>/audit.jsonl``:
  ``{ts, event: "access_denied", what, run_id, requester: {user_id, sid_hash}}``. The requester still gets the same
  plain 404 as for an unknown id, so the log is the only place the attempt shows (W14 "차단 근거").
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import re
import tempfile
from collections.abc import Callable, Iterator, Mapping
from datetime import datetime
from pathlib import Path
from typing import Any

from safeslot.api.sessions import Session
from safeslot.config import TZ

__all__ = ["AuditLog", "RunRecords", "owner_of", "owns", "sid_digest", "sid_hash"]

logger = logging.getLogger(__name__)

RECORD_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{2,63}$")


def sid_digest(sid: str) -> str:
    """The whole sha256 of a session id (what ownership is checked against)."""
    return hashlib.sha256(sid.encode("utf-8")).hexdigest()


def sid_hash(sid: str) -> str:
    """The first 16 hex digits of sha256(sid): the session's name in records and logs."""
    return sid_digest(sid)[:16]


def owner_of(session: Session) -> dict[str, str]:
    """The ``owner`` of a record started by ``session``."""
    digest = sid_digest(session.sid)
    return {"sid_hash": digest[:16], "user_id": session.user_id, "sid_digest": digest}


def owns(owner: Mapping[str, Any], session: Session) -> bool:
    """Whether ``session`` (the same sandbox session and the same principal) owns a record with ``owner``."""
    stored = owner.get("sid_digest")
    return (isinstance(stored, str) and owner.get("user_id") == session.user_id
            and hmac.compare_digest(stored, sid_digest(session.sid)))


def _wall_now() -> datetime:
    return datetime.now(TZ)


def _write_json(path: Path, value: Any) -> None:
    """Write ``value`` to ``path`` atomically (a temp file in the same folder, then a rename)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(value, handle, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


class RunRecords:
    """The run records under ``root`` (``<var>/runs``), one ``<run_id>.json`` each."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def path(self, run_id: str) -> Path | None:
        """Where the record of ``run_id`` lives; None for an id that is not a plain name."""
        return self.root / f"{run_id}.json" if RECORD_NAME.match(run_id) else None

    def write(self, record: Mapping[str, Any]) -> None:
        """Store ``record`` (replacing the previous version atomically)."""
        path = self.path(str(record["run_id"]))
        if path is None:
            raise ValueError(f"not a run id: {record['run_id']!r}")
        _write_json(path, dict(record))

    def delete(self, run_id: str) -> None:
        """Forget the record of ``run_id`` (no error when there is none)."""
        path = self.path(run_id)
        if path is not None:
            path.unlink(missing_ok=True)

    def load(self) -> Iterator[dict[str, Any]]:
        """Every readable record (a file that is not a record object is skipped and logged)."""
        if not self.root.is_dir():
            return
        for path in sorted(self.root.glob("*.json")):
            try:
                record = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                logger.warning("unreadable run record %s skipped", path.name)
                continue
            if isinstance(record, dict) and record.get("run_id") == path.stem and isinstance(record.get("owner"), dict):
                yield record
            else:
                logger.warning("malformed run record %s skipped", path.name)


class AuditLog:
    """``<var>/audit.jsonl``: refused accesses, one JSON line each."""

    def __init__(self, path: Path, *, now: Callable[[], datetime] = _wall_now) -> None:
        self.path = path
        self._now = now

    def denied(self, what: str, run_id: str, requester: Session) -> None:
        """Record that ``requester`` asked for ``what`` of ``run_id``, which belongs to someone else."""
        entry = {"ts": self._now().isoformat(timespec="seconds"), "event": "access_denied", "what": what,
                 "run_id": run_id, "requester": {"user_id": requester.user_id, "sid_hash": sid_hash(requester.sid)}}
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except OSError:  # the refusal itself must never fail because the log cannot be written
            logger.exception("audit log %s could not be written", self.path)

    def entries(self) -> list[dict[str, Any]]:
        """Every entry so far (tests and operators)."""
        try:
            lines = self.path.read_text(encoding="utf-8").splitlines()
        except FileNotFoundError:
            return []
        return [json.loads(line) for line in lines if line.strip()]
