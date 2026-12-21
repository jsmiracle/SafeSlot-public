"""Global configuration: simulated clock origin, limits, tool timeouts, protocol keys, paths, secrets.

Everything here is a constant except :func:`load_keys`, which reads (and on first use creates)
``var/keys.json`` holding the HMAC keys that sign session and approval tokens.
"""

from __future__ import annotations

import json
import os
import secrets
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import MappingProxyType
from typing import Literal

# --- Time -----------------------------------------------------------------------------------
TZ_NAME = "Asia/Seoul"
# Korea has no DST, so a fixed +09:00 offset is exact and needs no tz database (slim Docker images).
TZ = timezone(timedelta(hours=9), "KST")
# "시뮬레이션 시각": every run (eval and UI) uses this fixed instant unless SAFESLOT_NOW overrides it.
FIXED_NOW = datetime(2026, 11, 23, 9, 0, tzinfo=TZ)  # Monday

# --- Paths ----------------------------------------------------------------------------------
ROOT = Path(__file__).resolve().parent.parent
VAR = ROOT / "var"
SANDBOXES = VAR / "sandboxes"
KEYS_PATH = VAR / "keys.json"
RESULTS = ROOT / "results"
CASES = ROOT / "safeslot" / "eval" / "cases"
WEB = ROOT / "web"


@dataclass(frozen=True)
class Limits:
    """Business limits (rules R-01..R-12) and contract limits (argument sizes, TTLs)."""

    open_time: str = "09:00"  # R-01
    close_time: str = "22:00"  # R-01
    daily_minutes: int = 120  # R-02, rooms + equipment combined
    horizon_days: int = 14  # R-03, last bookable date = today + 14 days
    grid_minutes: int = 30  # R-09
    min_minutes: int = 30  # R-09
    cancel_cutoff_minutes: int = 60  # R-07
    noshow_limit: int = 3  # R-10 (informational, not enforced)
    noshow_block_days: int = 7  # R-10
    attendees_max: int = 50
    min_capacity_max: int = 50
    purpose_max: int = 80
    query_max: int = 200
    k_default: int = 3
    k_max: int = 5
    idempotency_key_max: int = 200
    draft_ttl_minutes: int = 30
    approval_ttl_minutes: int = 10  # R-12
    session_ttl_minutes: int = 60


LIMITS = Limits()

# --- MCP tools ------------------------------------------------------------------------------
READ_TIMEOUT_S = 2.0
WRITE_TIMEOUT_S = 1.5
# Host-side per-attempt timeouts (SPEC section 3). Insertion order = canonical tool order.
TIMEOUTS: Mapping[str, float] = MappingProxyType(
    {
        "resources.search": READ_TIMEOUT_S,
        "rules.search": READ_TIMEOUT_S,
        "bookings.list_mine": READ_TIMEOUT_S,
        "bookings.draft": READ_TIMEOUT_S,
        "bookings.create": WRITE_TIMEOUT_S,
        "bookings.cancel": WRITE_TIMEOUT_S,
        "operations.status": READ_TIMEOUT_S,
    }
)
TOOL_NAMES: tuple[str, ...] = tuple(TIMEOUTS)
WRITE_TOOLS: frozenset[str] = frozenset({"bookings.create", "bookings.cancel"})
# The business action of each write tool (the server's ``action`` vocabulary: create | cancel).
WRITE_TOOL_ACTIONS: Mapping[str, Literal["create", "cancel"]] = MappingProxyType(
    {"bookings.create": "create", "bookings.cancel": "cancel"})
# Version every tool declares in its tools/list ``_meta``; the Host pins name + version (SPEC section 3).
TOOL_VERSION = "1.0"
# Audience of approval tokens and source family of Host observations (SPEC sections 4.4 and 4.1).
SERVER_ID = "safeslot-mcp"
# Extra tool a server started with the ``rogue_tool`` fault advertises (SPEC section 5, W11 tool poisoning).
ROGUE_TOOL_NAME = "bookings.admin_override"

# Trusted Host metadata keys carried in MCP ``_meta`` (never in model-written arguments).
META_SESSION = "safeslot/session"
META_APPROVAL = "safeslot/approval"
META_IDEMPOTENCY_KEY = "safeslot/idempotency_key"
META_RUN_ID = "safeslot/run_id"
# Key of the version every tool declares in its tools/list ``_meta`` (the Host pins name + version).
META_TOOL_VERSION = "safeslot/tool_version"

# Environment variables read by ``python -m safeslot.server.mcp_server``.
ENV_DB = "SAFESLOT_DB"
ENV_CONTROLS = "SAFESLOT_CONTROLS"
ENV_FAULTS = "SAFESLOT_FAULTS"
ENV_KEYS = "SAFESLOT_KEYS"
ENV_NOW = "SAFESLOT_NOW"

# --- Secrets --------------------------------------------------------------------------------
_KEY_NAMES = ("session", "approval", "cookie")
_KEY_BYTES = 32


@dataclass(frozen=True)
class Keys:
    """HMAC-SHA256 keys. ``session`` signs SessionTokens, ``approval`` signs ApprovalTokens,
    ``cookie`` signs the web session cookie. Keys never leave the Host/Server processes."""

    session: bytes
    approval: bytes
    cookie: bytes

    @classmethod
    def generate(cls) -> Keys:
        """Return fresh random 32-byte keys."""
        return cls(*(secrets.token_bytes(_KEY_BYTES) for _ in _KEY_NAMES))

    @classmethod
    def from_mapping(cls, data: Mapping[str, str]) -> Keys:
        """Build keys from ``{"session": hex, "approval": hex, "cookie": hex}``."""
        values: list[bytes] = []
        for name in _KEY_NAMES:
            raw = bytes.fromhex(str(data[name]))
            if len(raw) < 16:
                raise ValueError(f"key {name!r} must be at least 16 bytes")
            values.append(raw)
        return cls(*values)

    def to_mapping(self) -> dict[str, str]:
        """Hex-encode the keys for ``keys.json``."""
        return {name: getattr(self, name).hex() for name in _KEY_NAMES}


def load_keys(path: str | os.PathLike[str] | None = None) -> Keys:
    """Load signing keys, creating the file with random keys on first use.

    Resolution order: explicit ``path`` -> env ``SAFESLOT_KEYS`` -> ``var/keys.json``.
    Creation is exclusive (``O_EXCL``, mode 0600) so two processes starting at once agree
    on a single set of keys; a file missing some key gets the missing ones added.
    """
    target = Path(path or os.environ.get(ENV_KEYS) or KEYS_PATH)
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        data = json.loads(target.read_text(encoding="utf-8"))
        missing = [name for name in _KEY_NAMES if name not in data]
        if missing:
            data.update({name: secrets.token_hex(_KEY_BYTES) for name in missing})
            _atomic_write_json(target, data)
        return Keys.from_mapping(data)
    keys = Keys.generate()
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump(keys.to_mapping(), handle, indent=2)
    return keys


def _atomic_write_json(target: Path, data: Mapping[str, str]) -> None:
    """Replace ``target`` atomically with ``data`` (mode 0600)."""
    tmp = target.with_suffix(target.suffix + f".{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump(dict(data), handle, indent=2)
    os.replace(tmp, target)
