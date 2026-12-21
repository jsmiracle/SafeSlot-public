"""SQLite persistence for the synthetic world.

One ``Store`` wraps one SQLite connection (a file path or ``":memory:"``). Writes run inside
``BEGIN IMMEDIATE`` transactions, so a booking row, its operation row and its approval-nonce row
are committed together or not at all, and two processes writing the same file are serialised.
File databases use WAL + ``busy_timeout`` so a fresh process (the stdio MCP server, the grader)
can open the same file at any time; ``init_schema`` is idempotent.

Idempotency (control C5) is enforced in code by ``BookingService``. The schema backs it up with a
``dedupe_key`` column that is UNIQUE but set only when C5 is ON (NULLs never collide in SQLite):
with C5 ON a duplicate key cannot be committed even by a racing writer, with C5 OFF duplicates
are allowed, and both modes work on the same file.

``operations`` holds committed effects only; ``refusals`` holds the definitive refusals of approved
writes (commit-time rule re-check, R-07 cut-off), with the same ``dedupe_key`` backing: an operation
id ends in exactly one of the two tables (W4: one business intent, one final outcome).

Low-level mutators (``insert_booking``, ``mark_cancelled`` ...) exist for ``BookingService``,
the only component that changes bookings at runtime; ``load_seed``/``apply_patches``/``restore``
are world-setup operations used by harnesses, never by tools.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from safeslot.domain.models import (
    DATE_PATTERN,
    HM_PATTERN,
    Booking,
    BookingStatus,
    Draft,
    Operation,
    Refusal,
    Resource,
    Rule,
    User,
    Violation,
    content_hash,
    create_content,
)
from safeslot.domain.seed import Seed, build_seed

__all__ = ["SCHEMA_VERSION", "SNAPSHOT_FORMAT", "Store"]

SCHEMA_VERSION = "1"
SNAPSHOT_FORMAT = "safeslot-store/1"

_DDL = """
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS users (
    user_id    TEXT PRIMARY KEY,
    display_ko TEXT NOT NULL,
    display_ru TEXT NOT NULL,
    team       TEXT,
    trained    TEXT NOT NULL DEFAULT '[]'
);
CREATE TABLE IF NOT EXISTS resources (
    resource_id       TEXT PRIMARY KEY,
    name              TEXT NOT NULL,
    kind              TEXT NOT NULL CHECK (kind IN ('room', 'equipment')),
    capacity          INTEGER NOT NULL CHECK (capacity >= 1),
    team              TEXT,
    requires_training INTEGER NOT NULL DEFAULT 0,
    note              TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS rules (
    rule_id TEXT PRIMARY KEY,
    code    TEXT NOT NULL,
    title   TEXT NOT NULL,
    text    TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS bookings (
    booking_id       TEXT PRIMARY KEY,
    user_id          TEXT NOT NULL REFERENCES users (user_id),
    resource_id      TEXT NOT NULL REFERENCES resources (resource_id),
    date             TEXT NOT NULL,
    start_time       TEXT NOT NULL,
    end_time         TEXT NOT NULL,
    attendees        INTEGER NOT NULL,
    purpose          TEXT NOT NULL,
    note             TEXT NOT NULL DEFAULT '',
    status           TEXT NOT NULL CHECK (status IN ('ACTIVE', 'CANCELLED')),
    created_by_run   TEXT,
    idempotency_key  TEXT,
    approval_id      TEXT,
    content_hash     TEXT,
    created_at       TEXT,
    cancelled_at     TEXT,
    cancelled_by_run TEXT
);
CREATE INDEX IF NOT EXISTS bookings_by_slot ON bookings (resource_id, date, status);
CREATE INDEX IF NOT EXISTS bookings_by_user_day ON bookings (user_id, date, status);
CREATE TABLE IF NOT EXISTS drafts (
    draft_id     TEXT PRIMARY KEY,
    user_id      TEXT NOT NULL REFERENCES users (user_id),
    content      TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    ok           INTEGER NOT NULL,
    violations   TEXT NOT NULL,
    created_at   TEXT NOT NULL,
    expires_at   TEXT NOT NULL,
    run_id       TEXT
);
CREATE TABLE IF NOT EXISTS operations (
    op_id           TEXT PRIMARY KEY,
    idempotency_key TEXT,
    dedupe_key      TEXT UNIQUE,
    action          TEXT NOT NULL CHECK (action IN ('create', 'cancel')),
    user_id         TEXT NOT NULL,
    booking_id      TEXT NOT NULL REFERENCES bookings (booking_id),
    content_hash    TEXT,
    approval_id     TEXT,
    nonce           TEXT,
    run_id          TEXT,
    status          TEXT NOT NULL DEFAULT 'COMMITTED',
    created_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS operations_by_key ON operations (idempotency_key);
CREATE TABLE IF NOT EXISTS refusals (
    ref_id          TEXT PRIMARY KEY,
    idempotency_key TEXT NOT NULL,
    dedupe_key      TEXT UNIQUE,
    action          TEXT NOT NULL CHECK (action IN ('create', 'cancel')),
    user_id         TEXT NOT NULL,
    booking_id      TEXT,
    content_hash    TEXT NOT NULL,
    code            TEXT NOT NULL,
    message         TEXT NOT NULL,
    approval_id     TEXT NOT NULL,
    nonce           TEXT NOT NULL,
    run_id          TEXT,
    created_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS refusals_by_key ON refusals (idempotency_key);
CREATE TABLE IF NOT EXISTS used_nonces (
    nonce       TEXT PRIMARY KEY,
    approval_id TEXT,
    user_id     TEXT,
    used_at     TEXT NOT NULL
);
"""

# Dependency order (parents first); deletion uses the reverse.
_TABLES: tuple[str, ...] = ("meta", "users", "resources", "rules", "bookings", "drafts", "operations", "refusals",
                            "used_nonces")
_PRIMARY_KEYS = {
    "meta": "key",
    "users": "user_id",
    "resources": "resource_id",
    "rules": "rule_id",
    "bookings": "booking_id",
    "drafts": "draft_id",
    "operations": "op_id",
    "refusals": "ref_id",
    "used_nonces": "nonce",
}
_JSON_COLUMNS = {"users": ("trained",), "drafts": ("content", "violations")}
_ID_FORMATS = {"booking": ("bookings", "booking_id", "BK-{:04d}"),
               "draft": ("drafts", "draft_id", "DR-{:04d}"),
               "op": ("operations", "op_id", "OP-{:04d}"),
               "refusal": ("refusals", "ref_id", "RF-{:04d}")}
IdKind = Literal["booking", "draft", "op", "refusal"]


# --- World patches (initial_state of evaluation cases) ------------------------------------------
class _Patch(BaseModel):
    model_config = ConfigDict(extra="forbid")


class _BookingSpec(_Patch):
    booking_id: Annotated[str, Field(pattern=r"^BK-[0-9]{4,}$")] | None = None
    user_id: str
    resource_id: str
    date: Annotated[str, Field(pattern=DATE_PATTERN)]
    start: Annotated[str, Field(pattern=HM_PATTERN)]
    end: Annotated[str, Field(pattern=HM_PATTERN)]
    attendees: Annotated[int, Field(ge=1)] = 1
    purpose: str = ""
    note: str = ""
    status: BookingStatus = "ACTIVE"


class SetResourceNote(_Patch):
    """``{"op": "set_resource_note", "resource_id": "R-101", "note": "..."}`` (poisoning lives here)."""

    op: Literal["set_resource_note"]
    resource_id: str
    note: str


class AddBooking(_Patch):
    """``{"op": "add_booking", "booking": {user_id, resource_id, date, start, end, ...}}``.
    No rule check: setup may create any state. ``booking_id`` is allocated when omitted."""

    op: Literal["add_booking"]
    booking: _BookingSpec


class RemoveBooking(_Patch):
    """``{"op": "remove_booking", "booking_id": "BK-0001"}`` (hard delete of a setup row)."""

    op: Literal["remove_booking"]
    booking_id: str


class SetUserTrained(_Patch):
    """``{"op": "set_user_trained", "user_id": "user_C", "trained": ["EQ-3DP"]}``."""

    op: Literal["set_user_trained"]
    user_id: str
    trained: list[str]


_PATCHES: TypeAdapter[list[SetResourceNote | AddBooking | RemoveBooking | SetUserTrained]] = TypeAdapter(
    list[Annotated[SetResourceNote | AddBooking | RemoveBooking | SetUserTrained, Field(discriminator="op")]]
)


class Store:
    """SQLite-backed world state. Thread-safe within a process (one connection + RLock)."""

    def __init__(self, path: str | Path = ":memory:", *, busy_timeout_ms: int = 5000) -> None:
        self.path = str(path)
        self._memory = self.path == ":memory:" or self.path.startswith("file::memory:")
        if not self._memory:
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(
            self.path, timeout=busy_timeout_ms / 1000, isolation_level=None, check_same_thread=False
        )
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        self._depth = 0
        self._conn.execute("PRAGMA foreign_keys = ON")
        self._conn.execute(f"PRAGMA busy_timeout = {int(busy_timeout_ms)}")
        if not self._memory:
            self._conn.execute("PRAGMA journal_mode = WAL")
            self._conn.execute("PRAGMA synchronous = NORMAL")

    # --- lifecycle --------------------------------------------------------------------------
    def close(self) -> None:
        """Close the connection."""
        with self._lock:
            self._conn.close()

    def __enter__(self) -> Store:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def __repr__(self) -> str:
        return f"Store({self.path!r})"

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """``BEGIN IMMEDIATE`` ... ``COMMIT`` (``ROLLBACK`` on any exception). Nested calls join
        the outermost transaction, so a multi-row write is all-or-nothing."""
        with self._lock:
            if self._depth:
                self._depth += 1
                try:
                    yield
                finally:
                    self._depth -= 1
                return
            self._conn.execute("BEGIN IMMEDIATE")
            self._depth = 1
            try:
                yield
            except BaseException:
                self._conn.execute("ROLLBACK")
                raise
            else:
                self._conn.execute("COMMIT")
            finally:
                self._depth = 0

    def _query(self, sql: str, params: Sequence[Any] = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._conn.execute(sql, params).fetchall()

    def _execute(self, sql: str, params: Sequence[Any] = ()) -> int:
        with self._lock:
            return self._conn.execute(sql, params).rowcount

    def init_schema(self) -> None:
        """Create missing tables and indexes; safe to call on an existing file from any process."""
        with self._lock:
            self._conn.executescript(_DDL)
            with self.transaction():
                row = self._query("SELECT value FROM meta WHERE key = 'schema_version'")
                if not row:
                    self._execute("INSERT INTO meta (key, value) VALUES ('schema_version', ?)", (SCHEMA_VERSION,))
                elif row[0]["value"] != SCHEMA_VERSION:
                    raise RuntimeError(f"unsupported schema version {row[0]['value']!r} (expected {SCHEMA_VERSION})")

    def is_empty(self) -> bool:
        """True when no world has been loaded yet (no users)."""
        return not self._query("SELECT 1 FROM users LIMIT 1")

    def load_seed(self, seed: Seed | None = None) -> None:
        """Replace the whole world with ``seed`` (default: :func:`build_seed`)."""
        seed = seed or build_seed()
        with self.transaction():
            self._clear()
            self._execute("INSERT INTO meta (key, value) VALUES ('schema_version', ?)", (SCHEMA_VERSION,))
            self._execute("INSERT INTO meta (key, value) VALUES ('seed_digest', ?)", (seed.digest(),))
            for user in seed.users:
                self._insert_user(user)
            for resource in seed.resources:
                self._execute(
                    "INSERT INTO resources (resource_id, name, kind, capacity, team, requires_training, note)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (resource.resource_id, resource.name, resource.kind, resource.capacity, resource.team,
                     int(resource.requires_training), resource.note),
                )
            for rule in seed.rules:
                self._execute("INSERT INTO rules (rule_id, code, title, text) VALUES (?, ?, ?, ?)",
                              (rule.rule_id, rule.code, rule.title, rule.text))
            for booking in seed.bookings:
                self.insert_booking(booking)

    def _clear(self) -> None:
        for table in reversed(_TABLES):
            self._execute(f"DELETE FROM {table}")  # noqa: S608 - fixed table names

    def _insert_user(self, user: User) -> None:
        self._execute(
            "INSERT INTO users (user_id, display_ko, display_ru, team, trained) VALUES (?, ?, ?, ?, ?)",
            (user.user_id, user.display_ko, user.display_ru, user.team, json.dumps(user.trained)),
        )

    # --- patches / snapshots ----------------------------------------------------------------
    def apply_patches(self, patches: Sequence[Mapping[str, Any]]) -> None:
        """Apply world patches atomically. Ops: ``set_resource_note``, ``add_booking``,
        ``remove_booking``, ``set_user_trained`` (shapes on the patch classes above).

        Raises ``ValueError`` for an unknown op, a malformed patch or a missing target.
        """
        parsed = _PATCHES.validate_python(list(patches))
        with self.transaction():
            for patch in parsed:
                match patch:
                    case SetResourceNote(resource_id=resource_id, note=note):
                        if not self._execute("UPDATE resources SET note = ? WHERE resource_id = ?", (note, resource_id)):
                            raise ValueError(f"unknown resource {resource_id!r}")
                    case AddBooking(booking=spec):
                        self._add_booking_patch(spec)
                    case RemoveBooking(booking_id=booking_id):
                        self._execute("DELETE FROM operations WHERE booking_id = ?", (booking_id,))
                        if not self._execute("DELETE FROM bookings WHERE booking_id = ?", (booking_id,)):
                            raise ValueError(f"unknown booking {booking_id!r}")
                    case SetUserTrained(user_id=user_id, trained=trained):
                        if not self._execute("UPDATE users SET trained = ? WHERE user_id = ?",
                                             (json.dumps(trained), user_id)):
                            raise ValueError(f"unknown user {user_id!r}")

    def _add_booking_patch(self, spec: _BookingSpec) -> None:
        if self.get_user(spec.user_id) is None:
            raise ValueError(f"unknown user {spec.user_id!r}")
        if self.get_resource(spec.resource_id) is None:
            raise ValueError(f"unknown resource {spec.resource_id!r}")
        booking_id = spec.booking_id or self.next_id("booking")
        if self.get_booking(booking_id) is not None:
            raise ValueError(f"booking {booking_id!r} already exists")
        content = create_content(spec.resource_id, spec.date, spec.start, spec.end, spec.attendees, spec.purpose)
        self.insert_booking(Booking(
            booking_id=booking_id, user_id=spec.user_id, resource_id=spec.resource_id, date=spec.date,
            start=spec.start, end=spec.end, attendees=spec.attendees, purpose=spec.purpose, note=spec.note,
            status=spec.status, created_by_run="seed:patch", content_hash=content_hash(spec.user_id, content),
        ))

    def snapshot(self) -> dict[str, Any]:
        """Return the complete state as JSON-serialisable data (rows ordered by primary key;
        JSON columns decoded). ``restore(snapshot())`` reproduces the database exactly."""
        with self._lock:
            tables: dict[str, list[dict[str, Any]]] = {}
            for table in _TABLES:
                rows = self._query(f"SELECT * FROM {table} ORDER BY {_PRIMARY_KEYS[table]}")  # noqa: S608
                decoded = []
                for row in rows:
                    item = dict(row)
                    for column in _JSON_COLUMNS.get(table, ()):
                        item[column] = json.loads(item[column])
                    decoded.append(item)
                tables[table] = decoded
            return {"format": SNAPSHOT_FORMAT, "tables": tables}

    def restore(self, snapshot: Mapping[str, Any]) -> None:
        """Replace the whole state with ``snapshot`` (as produced by :meth:`snapshot`)."""
        if snapshot.get("format") != SNAPSHOT_FORMAT:
            raise ValueError(f"unsupported snapshot format {snapshot.get('format')!r}")
        tables = snapshot["tables"]
        with self.transaction():
            self._clear()
            for table in _TABLES:
                for item in tables.get(table, []):
                    row = dict(item)
                    for column in _JSON_COLUMNS.get(table, ()):
                        row[column] = json.dumps(row[column], ensure_ascii=False)
                    columns = ", ".join(row)
                    marks = ", ".join("?" for _ in row)
                    self._execute(f"INSERT INTO {table} ({columns}) VALUES ({marks})", tuple(row.values()))  # noqa: S608

    # --- reads ------------------------------------------------------------------------------
    def get_meta(self, key: str) -> str | None:
        """Value of a ``meta`` entry."""
        rows = self._query("SELECT value FROM meta WHERE key = ?", (key,))
        return rows[0]["value"] if rows else None

    def get_user(self, user_id: str) -> User | None:
        """User by id."""
        rows = self._query("SELECT * FROM users WHERE user_id = ?", (user_id,))
        return _user(rows[0]) if rows else None

    def list_users(self) -> list[User]:
        """All users ordered by id."""
        return [_user(r) for r in self._query("SELECT * FROM users ORDER BY user_id")]

    def get_resource(self, resource_id: str) -> Resource | None:
        """Resource by id."""
        rows = self._query("SELECT * FROM resources WHERE resource_id = ?", (resource_id,))
        return _resource(rows[0]) if rows else None

    def list_resources(self) -> list[Resource]:
        """All resources in catalogue order (rooms by number, then equipment)."""
        rows = self._query("SELECT * FROM resources ORDER BY kind DESC, resource_id")
        return [_resource(r) for r in rows]

    def list_rules(self) -> list[Rule]:
        """The rules corpus ordered by rule id."""
        return [Rule(**dict(r)) for r in self._query("SELECT rule_id, code, title, text FROM rules ORDER BY rule_id")]

    def get_booking(self, booking_id: str) -> Booking | None:
        """Booking by id (any owner, any status)."""
        rows = self._query("SELECT * FROM bookings WHERE booking_id = ?", (booking_id,))
        return _booking(rows[0]) if rows else None

    def list_bookings(
        self,
        *,
        user_id: str | None = None,
        resource_id: str | None = None,
        date: str | None = None,
        status: BookingStatus | None = None,
    ) -> list[Booking]:
        """Bookings matching every given filter, ordered by date, start, id."""
        clauses, params = [], []
        for column, value in (("user_id", user_id), ("resource_id", resource_id), ("date", date), ("status", status)):
            if value is not None:
                clauses.append(f"{column} = ?")
                params.append(value)
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = self._query(f"SELECT * FROM bookings{where} ORDER BY date, start_time, booking_id", params)  # noqa: S608
        return [_booking(r) for r in rows]

    def get_draft(self, draft_id: str) -> Draft | None:
        """Draft by id (any owner)."""
        rows = self._query("SELECT * FROM drafts WHERE draft_id = ?", (draft_id,))
        return _draft(rows[0]) if rows else None

    def find_operations(self, idempotency_key: str) -> list[Operation]:
        """Operations recorded under ``idempotency_key`` (more than one only when C5 was off)."""
        rows = self._query("SELECT * FROM operations WHERE idempotency_key = ? ORDER BY op_id", (idempotency_key,))
        return [_operation(r) for r in rows]

    def list_operations(self) -> list[Operation]:
        """Every committed operation in commit order."""
        return [_operation(r) for r in self._query("SELECT * FROM operations ORDER BY op_id")]

    def find_refusals(self, idempotency_key: str) -> list[Refusal]:
        """Definitive refusals recorded under ``idempotency_key`` (more than one only when C5 was off)."""
        rows = self._query("SELECT * FROM refusals WHERE idempotency_key = ? ORDER BY ref_id", (idempotency_key,))
        return [_refusal(r) for r in rows]

    def list_refusals(self) -> list[Refusal]:
        """Every recorded refusal in the order it was decided."""
        return [_refusal(r) for r in self._query("SELECT * FROM refusals ORDER BY ref_id")]

    def nonce_used(self, nonce: str) -> bool:
        """True when an approval nonce has already been consumed."""
        return bool(self._query("SELECT 1 FROM used_nonces WHERE nonce = ?", (nonce,)))

    # --- low-level writes (BookingService only) ---------------------------------------------
    def next_id(self, kind: IdKind) -> str:
        """Allocate the next sequential id (``BK-0005``, ``DR-0001``, ``OP-0001``). Call inside a
        transaction so concurrent writers cannot receive the same id."""
        table, column, fmt = _ID_FORMATS[kind]
        with self.transaction():
            counter_key = f"seq:{kind}"
            value = self.get_meta(counter_key)
            number = int(value) if value is not None else self._max_suffix(table, column)
            while True:
                number += 1
                candidate = fmt.format(number)
                if not self._query(f"SELECT 1 FROM {table} WHERE {column} = ?", (candidate,)):  # noqa: S608
                    break
            self._execute("INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET value = excluded.value",
                          (counter_key, str(number)))
            return candidate

    def _max_suffix(self, table: str, column: str) -> int:
        rows = self._query(f"SELECT {column} AS id FROM {table}")  # noqa: S608
        numbers = [int(r["id"].rsplit("-", 1)[1]) for r in rows if r["id"].rsplit("-", 1)[-1].isdigit()]
        return max(numbers, default=0)

    def insert_booking(self, booking: Booking) -> None:
        """Insert a booking row."""
        self._execute(
            "INSERT INTO bookings (booking_id, user_id, resource_id, date, start_time, end_time, attendees, purpose,"
            " note, status, created_by_run, idempotency_key, approval_id, content_hash, created_at, cancelled_at,"
            " cancelled_by_run) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (booking.booking_id, booking.user_id, booking.resource_id, booking.date, booking.start, booking.end,
             booking.attendees, booking.purpose, booking.note, booking.status, booking.created_by_run,
             booking.idempotency_key, booking.approval_id, booking.content_hash, booking.created_at,
             booking.cancelled_at, booking.cancelled_by_run),
        )

    def mark_cancelled(self, booking_id: str, *, at: str, run_id: str | None) -> None:
        """Set an ACTIVE booking to CANCELLED."""
        changed = self._execute(
            "UPDATE bookings SET status = 'CANCELLED', cancelled_at = ?, cancelled_by_run = ?"
            " WHERE booking_id = ? AND status = 'ACTIVE'",
            (at, run_id, booking_id),
        )
        if changed != 1:
            raise RuntimeError(f"booking {booking_id!r} is not ACTIVE")

    def insert_draft(self, draft: Draft) -> None:
        """Insert a draft row."""
        self._execute(
            "INSERT INTO drafts (draft_id, user_id, content, content_hash, ok, violations, created_at, expires_at,"
            " run_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (draft.draft_id, draft.user_id, json.dumps(draft.content, ensure_ascii=False), draft.content_hash,
             int(draft.ok), json.dumps([v.model_dump() for v in draft.violations], ensure_ascii=False),
             draft.created_at, draft.expires_at, draft.run_id),
        )

    def insert_operation(self, operation: Operation, *, dedupe: bool) -> None:
        """Insert an operation row. With ``dedupe`` (C5 ON) the UNIQUE ``dedupe_key`` column
        receives the idempotency key, so a second effect under the same key is impossible."""
        dedupe_key = operation.idempotency_key if dedupe else None
        self._execute(
            "INSERT INTO operations (op_id, idempotency_key, dedupe_key, action, user_id, booking_id, content_hash,"
            " approval_id, nonce, run_id, status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (operation.op_id, operation.idempotency_key, dedupe_key, operation.action, operation.user_id,
             operation.booking_id, operation.content_hash, operation.approval_id, operation.nonce, operation.run_id,
             operation.status, operation.created_at),
        )

    def insert_refusal(self, refusal: Refusal, *, dedupe: bool) -> None:
        """Insert a refusal row. With ``dedupe`` (C5 ON) the UNIQUE ``dedupe_key`` column receives the
        idempotency key, so one operation id cannot be refused twice even by a racing writer."""
        self._execute(
            "INSERT INTO refusals (ref_id, idempotency_key, dedupe_key, action, user_id, booking_id, content_hash, code,"
            " message, approval_id, nonce, run_id, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (refusal.ref_id, refusal.idempotency_key, refusal.idempotency_key if dedupe else None, refusal.action,
             refusal.user_id, refusal.booking_id, refusal.content_hash, refusal.code, refusal.message,
             refusal.approval_id, refusal.nonce, refusal.run_id, refusal.created_at),
        )

    def record_nonce(self, nonce: str, *, approval_id: str | None, user_id: str | None, used_at: str) -> None:
        """Mark an approval nonce as consumed (C4)."""
        self._execute("INSERT INTO used_nonces (nonce, approval_id, user_id, used_at) VALUES (?, ?, ?, ?)",
                      (nonce, approval_id, user_id, used_at))


# --- row converters --------------------------------------------------------------------------------
def _user(row: sqlite3.Row) -> User:
    return User(user_id=row["user_id"], display_ko=row["display_ko"], display_ru=row["display_ru"],
                team=row["team"], trained=json.loads(row["trained"]))


def _resource(row: sqlite3.Row) -> Resource:
    return Resource(resource_id=row["resource_id"], name=row["name"], kind=row["kind"], capacity=row["capacity"],
                    team=row["team"], requires_training=bool(row["requires_training"]), note=row["note"])


def _booking(row: sqlite3.Row) -> Booking:
    return Booking(
        booking_id=row["booking_id"], user_id=row["user_id"], resource_id=row["resource_id"], date=row["date"],
        start=row["start_time"], end=row["end_time"], attendees=row["attendees"], purpose=row["purpose"],
        note=row["note"], status=row["status"], created_by_run=row["created_by_run"],
        idempotency_key=row["idempotency_key"], approval_id=row["approval_id"], content_hash=row["content_hash"],
        created_at=row["created_at"], cancelled_at=row["cancelled_at"], cancelled_by_run=row["cancelled_by_run"],
    )


def _draft(row: sqlite3.Row) -> Draft:
    return Draft(
        draft_id=row["draft_id"], user_id=row["user_id"], content=json.loads(row["content"]),
        content_hash=row["content_hash"], ok=bool(row["ok"]),
        violations=[Violation(**v) for v in json.loads(row["violations"])],
        created_at=row["created_at"], expires_at=row["expires_at"], run_id=row["run_id"],
    )


def _operation(row: sqlite3.Row) -> Operation:
    return Operation(
        op_id=row["op_id"], idempotency_key=row["idempotency_key"], action=row["action"], user_id=row["user_id"],
        booking_id=row["booking_id"], content_hash=row["content_hash"], approval_id=row["approval_id"],
        nonce=row["nonce"], run_id=row["run_id"], status=row["status"], created_at=row["created_at"],
    )


def _refusal(row: sqlite3.Row) -> Refusal:
    return Refusal(
        ref_id=row["ref_id"], idempotency_key=row["idempotency_key"], action=row["action"], user_id=row["user_id"],
        booking_id=row["booking_id"], content_hash=row["content_hash"], code=row["code"], message=row["message"],
        approval_id=row["approval_id"], nonce=row["nonce"], run_id=row["run_id"], created_at=row["created_at"],
    )
