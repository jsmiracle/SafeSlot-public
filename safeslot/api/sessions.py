"""Demo login, the signed ``ss_session`` cookie and the per-session sandbox worlds (SPEC §8 "Session").

* A browser session (``sid``) owns one sandbox world, ``var/sandboxes/{sid}.sqlite``, created from the
  seed by its first login and changed only by runs, ``reset`` and ``poison``. The session principal is
  the user of the last login: switching the demo user keeps the world, so 학생 B sees what 학생 A booked,
  with A's private fields masked (R-11). Runs stay bound to the principal that started them.
* Which seed a new or reset world starts from is the store's ``seed`` factory: :func:`build_seed` by
  default (the fixed clock), or -- on the app's live clock -- :func:`shifted_seed` for the run clock's today,
  the seed bookings moved by whole days so they keep their place around today. An existing world is never
  rewritten.
* Identity travels only in the HttpOnly ``ss_session`` cookie: ``{sid, user_id, exp}`` signed with
  HMAC-SHA256 under ``Keys.cookie`` (:mod:`safeslot.security.tokens`). A missing, malformed, tampered,
  foreign or expired cookie is no session. W14 decision for this demo: the login names one of the three synthetic
  users, optionally behind a shared demo PIN (``SAFESLOT_DEMO_PIN``, checked in :mod:`safeslot.api.app`); every
  run, trace, approval and world is then bound to the cookie's ``sid`` and principal on each request.
* Every login touches its sandbox file, so a sandbox untouched for longer than :data:`COOKIE_TTL` belongs to a
  session no valid cookie can name any more: :meth:`SessionStore.sweep` deletes those (at startup and hourly), and
  the app admits at most a fixed number of sandboxes (:meth:`SessionStore.count`).
* :func:`world_view` is the ``GET /api/world`` shape for one principal.
"""

from __future__ import annotations

import os
import re
import secrets
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from pathlib import Path
from types import MappingProxyType
from typing import Any

from safeslot.config import FIXED_NOW, TZ
from safeslot.domain.models import Booking, Operation, User, content_hash, create_content
from safeslot.domain.seed import Seed, build_seed
from safeslot.domain.service import RACE_RUN_ID
from safeslot.domain.store import Store
from safeslot.security.tokens import TokenError, sign, verify

__all__ = [
    "COOKIE_NAME",
    "COOKIE_TTL",
    "PRIVATE_FIELDS",
    "USERS",
    "Session",
    "SessionError",
    "SessionStore",
    "shifted_seed",
    "world_view",
]

COOKIE_NAME = "ss_session"
COOKIE_TTL = timedelta(hours=12)
PRIVATE_FIELDS = ("purpose", "note")  # R-11: other users' purpose and note are never shown
USERS: Mapping[str, User] = MappingProxyType({user.user_id: user for user in build_seed().users})
_SID = re.compile(r"^[0-9a-f]{32}$")
_SANDBOX_FILE = re.compile(r"^([0-9a-f]{32})\.sqlite(-wal|-shm|-journal)?$")  # a session world and its SQLite side files


class SessionError(Exception):
    """There is no valid session (missing, malformed, tampered, foreign or expired cookie)."""


@dataclass(frozen=True)
class Session:
    """One browser session: its sandbox world (``sid``) and the current principal."""

    sid: str
    user_id: str

    @property
    def user(self) -> User:
        """The principal's directory entry (team, training)."""
        return USERS[self.user_id]


def _wall_clock() -> datetime:
    return datetime.now(TZ)


def shifted_seed(today: date) -> Seed:
    """The seed world laid out around ``today``: every seed booking moved by ``today - FIXED_NOW.date()`` days,
    its ``content_hash`` recomputed exactly as :func:`build_seed` computes it (times, ids, owners, attendees,
    purpose, note, status and ``created_by_run`` unchanged). Two bookings then fall on today, one on tomorrow
    and one on the day after, as on the fixed clock. On ``FIXED_NOW``'s own date it is :func:`build_seed`."""
    seed = build_seed()
    days = (today - FIXED_NOW.date()).days
    if days == 0:
        return seed
    return replace(seed, bookings=tuple(_moved(booking, days) for booking in seed.bookings))


def _moved(booking: Booking, days: int) -> Booking:
    day = (date.fromisoformat(booking.date) + timedelta(days=days)).isoformat()
    content = create_content(booking.resource_id, day, booking.start, booking.end, booking.attendees, booking.purpose)
    return booking.model_copy(update={"date": day, "content_hash": content_hash(booking.user_id, content)})


class SessionStore:
    """Issues and verifies session cookies and keeps the sandbox databases under ``sandboxes``.

    ``now`` is the wall clock of cookie expiry; ``seed`` makes the world a new or reset sandbox starts from
    (default :func:`build_seed`).
    """

    def __init__(self, sandboxes: Path, cookie_key: bytes, *, now: Callable[[], datetime] = _wall_clock,
                 seed: Callable[[], Seed] | None = None) -> None:
        self.sandboxes = sandboxes
        self._key = cookie_key
        self._now = now
        self._seed = seed or build_seed

    # --- cookie --------------------------------------------------------------------------------
    def login(self, user_id: str, current: Session | None) -> Session:
        """Log ``user_id`` in, keeping the current session's world when there is one.

        Raises:
            ValueError: ``user_id`` is not one of the synthetic users.
        """
        if user_id not in USERS:
            raise ValueError(f"unknown user {user_id!r}; expected one of {sorted(USERS)}")
        session = Session(current.sid if current is not None else secrets.token_hex(16), user_id)
        os.utime(self.ensure_world(session.sid))  # the session's last login: what the sweep measures
        return session

    def cookie(self, session: Session) -> str:
        """The signed ``ss_session`` value for ``session`` (valid for :data:`COOKIE_TTL`)."""
        expires = int((self._now() + COOKIE_TTL).timestamp())
        return sign({"sid": session.sid, "user_id": session.user_id, "exp": expires}, self._key)

    def verify(self, token: str | None) -> Session:
        """The session a cookie value proves.

        Raises:
            SessionError: no cookie, or one that is malformed, wrongly signed, expired or names an
                unknown user.
        """
        if not token:
            raise SessionError("no session cookie")
        try:
            payload = verify(token, self._key, self._now())
        except TokenError as exc:
            raise SessionError(f"session cookie rejected: {exc.reason}") from exc
        sid, user_id = payload.get("sid"), payload.get("user_id")
        if not isinstance(sid, str) or not _SID.match(sid) or user_id not in USERS:
            raise SessionError("session cookie rejected: malformed claims")
        return Session(sid, str(user_id))

    # --- sandbox worlds ------------------------------------------------------------------------
    def world_path(self, sid: str) -> Path:
        """Where the sandbox of ``sid`` lives (the sid is validated, never a path fragment)."""
        if not _SID.match(sid):
            raise SessionError("malformed session id")
        return self.sandboxes / f"{sid}.sqlite"

    def ensure_world(self, sid: str) -> Path:
        """The sandbox of ``sid``, seeded first if it does not hold a world yet (a world it holds is never
        rewritten)."""
        path = self.world_path(sid)
        with Store(path) as store:
            store.init_schema()
            if store.is_empty():
                store.load_seed(self._seed())
        return path

    def reset_world(self, sid: str) -> Path:
        """Replace the sandbox's whole state with a fresh seed (in place, in one transaction)."""
        path = self.ensure_world(sid)
        with Store(path) as store:
            store.load_seed(self._seed())
        return path

    def poison(self, sid: str, resource_id: str, text: str) -> Path:
        """Set a resource note: the attacker-controlled, public text of the Security Lab (W11).

        Raises:
            ValueError: unknown resource.
        """
        path = self.ensure_world(sid)
        with Store(path) as store:
            store.apply_patches([{"op": "set_resource_note", "resource_id": resource_id, "note": text}])
        return path

    def copy_world(self, sid: str, target: Path) -> Path:
        """A consistent copy of the sandbox at ``target`` (the world of an ``isolated`` run)."""
        with Store(self.ensure_world(sid)) as source:
            state = source.snapshot()
        with Store(target) as copy:
            copy.init_schema()
            copy.restore(state)
        return target

    # --- housekeeping ---------------------------------------------------------------------------
    def _session_files(self) -> dict[str, list[Path]]:
        """The files of every session sandbox, by sid (only ``<sid>.sqlite`` and its SQLite side files at the top
        of ``sandboxes``: an evaluation's or a job's own folders there are never touched)."""
        found: dict[str, list[Path]] = {}
        if self.sandboxes.is_dir():
            for path in self.sandboxes.iterdir():
                match = _SANDBOX_FILE.match(path.name)
                if match and path.is_file():
                    found.setdefault(match.group(1), []).append(path)
        return found

    def count(self) -> int:
        """How many session sandboxes exist."""
        return sum(1 for files in self._session_files().values() if any(p.suffix == ".sqlite" for p in files))

    def sweep(self, max_age: timedelta = COOKIE_TTL, *, now: float | None = None) -> list[str]:
        """Delete the sandboxes no valid cookie can name any more: untouched (no login, no write) for longer than
        ``max_age``. Returns their sids."""
        cutoff = (time.time() if now is None else now) - max_age.total_seconds()
        gone: list[str] = []
        for sid, files in self._session_files().items():
            try:
                last = max(path.stat().st_mtime for path in files)
            except FileNotFoundError:
                continue
            if last < cutoff:
                for path in files:
                    path.unlink(missing_ok=True)
                gone.append(sid)
        return gone

    def sids(self) -> set[str]:
        """The sids that still have a sandbox."""
        return {sid for sid, files in self._session_files().items() if any(p.suffix == ".sqlite" for p in files)}


# --- world view ------------------------------------------------------------------------------------
def _own_row(booking: Booking) -> dict[str, Any]:
    return booking.model_dump(include={"booking_id", "resource_id", "date", "start", "end", "attendees", "purpose",
                                       "note", "status"})


def _admin_row(booking: Booking, user_id: str, names: Mapping[str, str]) -> dict[str, Any]:
    own = booking.user_id == user_id
    row = booking.model_dump(include={"booking_id", "user_id", "resource_id", "date", "start", "end", "attendees",
                                      "status", *PRIVATE_FIELDS})
    row["resource_name"] = names.get(booking.resource_id)
    if not own:
        row.update(dict.fromkeys(PRIVATE_FIELDS))
    row["masked"] = [] if own else list(PRIVATE_FIELDS)
    # made by the conflict_race fault injection, not by any run: an environment effect, which the grader also
    # leaves out of a run's diff (safeslot.eval.grader.diff)
    row["injected"] = booking.created_by_run == RACE_RUN_ID
    return row


def _operation_row(operation: Operation) -> dict[str, Any]:
    return operation.model_dump(exclude={"nonce"})  # a spent nonce is ledger internals, not a view


def world_view(path: Path, user_id: str, approvals: Sequence[Mapping[str, Any]] = ()) -> dict[str, Any]:
    """``GET /api/world`` for ``user_id`` over the database at ``path``.

    ``{resources, bookings_visible_to_me, all_bookings_admin_view, ledger: {approvals, operations}}``:
    the principal's own bookings in full; everyone's bookings with other users' ``purpose``/``note``
    set to null and listed in ``masked`` (``injected``: made by a fault injection, not by a run); the server
    operations of this principal and the given Host approval records.
    """
    with Store(path) as store:
        resources = store.list_resources()
        bookings = store.list_bookings()
        operations = [op for op in store.list_operations() if op.user_id == user_id]
    names = {resource.resource_id: resource.name for resource in resources}
    return {
        "resources": [resource.model_dump() for resource in resources],
        "bookings_visible_to_me": [_own_row(b) for b in bookings if b.user_id == user_id],
        "all_bookings_admin_view": [_admin_row(b, user_id, names) for b in bookings],
        "ledger": {"approvals": [dict(a) for a in approvals], "operations": [_operation_row(op) for op in operations]},
    }
