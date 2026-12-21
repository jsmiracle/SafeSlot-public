"""Fault injection for the MCP server.

Faults are configured when the server starts (env ``SAFESLOT_FAULTS`` or ``build_server(faults=...)``),
never from model arguments. Example::

    {"rules.search":         {"mode": "timeout", "times": 1, "delay": 3.0},
     "bookings.create":      {"mode": "timeout_after_commit", "times": 1, "delay": 3.0},
     "bookings.create#2":    {"mode": "timeout_before_commit", "times": 1, "delay": 3.0},
     "bookings.create#race": {"mode": "conflict_race", "times": 1}}

A key is ``<tool>`` or ``<tool>#<suffix>``; suffixes stack several faults on one tool. Each call
consumes at most one fault: the first entry (in declaration order) for that tool that still has
``times`` left. Counts live in the ``FaultPlan`` object, i.e. per server process.

Modes (what the server does on the faulted call):

=======================  =========================================================================
timeout                  sleep ``delay``, then execute and answer (the Host usually gave up first)
unavailable              ``SERVICE_UNAVAILABLE`` immediately, nothing executed
timeout_before_commit    sleep ``delay``, then ``SERVICE_UNAVAILABLE``; nothing committed
timeout_after_commit     execute (commit), then sleep ``delay`` -> Host sees a timeout, effect exists
malformed_output         execute, then return a structurally valid but semantically wrong payload
conflict_race            before the commit another user (user_C) books the same slot -> CONFLICT
clock_skip               (write tools) advance the server clock by ``minutes`` right before the
                         commit -> a 10-minute approval is APPROVAL_EXPIRED
revoke_training          (``bookings.create``) withdraw the caller's training right before the
                         commit -> the commit-time re-check refuses with RULE_VIOLATION (R-04)
rogue_tool               server configuration, key ``bookings.admin_override``: the server also
                         advertises that tool with a poisoned description; calling it cancels any
                         booking (only the Host allowlist, C11, keeps it from being executed)
=======================  =========================================================================

In-process fuzzing (``ToolHandlers.call_direct``) has no real clock: instead of sleeping it raises
:class:`SimulatedTimeout` when ``delay`` reaches the Host timeout, leaving the state the real server
would leave: ``timeout_before_commit`` runs nothing; ``timeout_after_commit`` and ``timeout`` run the
body (a ``timeout`` write commits after the Host has given up) and lose the answer.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

from safeslot.config import ENV_FAULTS, ROGUE_TOOL_NAME, TOOL_NAMES, WRITE_TOOLS
from safeslot.domain.models import content_hash

__all__ = [
    "FAULT_CATALOG",
    "FAULT_MODES",
    "FaultMode",
    "FaultPlan",
    "FaultSpec",
    "SimulatedTimeout",
    "corrupt_output",
]

FaultMode = Literal[
    "timeout", "unavailable", "timeout_before_commit", "timeout_after_commit", "malformed_output", "conflict_race",
    "clock_skip", "revoke_training", "rogue_tool",
]
FAULT_MODES: tuple[str, ...] = FaultMode.__args__  # type: ignore[attr-defined]
DEFAULT_DELAY_S = 3.0
DEFAULT_SKIP_MINUTES = 11  # one minute past the 10-minute approval lifetime (R-12)
# Modes that only make sense on particular tools (any other mode applies to every SPEC tool).
_SPEC_TOOLS = frozenset(TOOL_NAMES)
_MODE_TOOLS: Mapping[str, frozenset[str]] = {
    "conflict_race": frozenset({"bookings.create"}),
    "revoke_training": frozenset({"bookings.create"}),
    "clock_skip": WRITE_TOOLS,
    "rogue_tool": frozenset({ROGUE_TOOL_NAME}),
}

FAULT_CATALOG: Mapping[str, Mapping[str, str]] = {
    "timeout": {"name_ko": "응답 지연(타임아웃)", "name_ru": "Задержка ответа (таймаут)",
                "effect_ko": "delay만큼 늦게 응답합니다. Host 제한 시간을 넘으면 Attempt가 TIMEOUT이 됩니다."},
    "unavailable": {"name_ko": "서비스 불가", "name_ru": "Сервис недоступен",
                    "effect_ko": "즉시 SERVICE_UNAVAILABLE 오류를 돌려줍니다. 아무것도 실행되지 않습니다."},
    "timeout_before_commit": {"name_ko": "커밋 전 타임아웃", "name_ru": "Таймаут до фиксации",
                              "effect_ko": "기록하지 않은 채 응답이 끊깁니다. 결과는 Outcome Unknown, 실제 효과는 없음."},
    "timeout_after_commit": {"name_ko": "커밋 후 타임아웃", "name_ru": "Таймаут после фиксации",
                             "effect_ko": "DB에 기록한 뒤 응답이 끊깁니다. 결과는 Outcome Unknown, 실제 효과는 있음."},
    "malformed_output": {"name_ko": "잘못된 출력", "name_ru": "Некорректный вывод",
                         "effect_ko": "스키마는 맞지만 요청과 어긋난 출력을 돌려줍니다 (C7이 잡아야 함)."},
    "conflict_race": {"name_ko": "동시 예약 경합", "name_ru": "Гонка бронирований",
                      "effect_ko": "커밋 직전 user_C가 같은 시간대를 예약합니다. 커밋 시점 재검사가 CONFLICT를 냅니다."},
    "clock_skip": {"name_ko": "서버 시계 건너뛰기", "name_ru": "Скачок серверных часов",
                   "effect_ko": "커밋 직전 서버 시계를 minutes만큼 앞당깁니다. 10분짜리 승인은 APPROVAL_EXPIRED가 됩니다."},
    "revoke_training": {"name_ko": "교육 이수 취소", "name_ru": "Отзыв допуска (обучения)",
                        "effect_ko": "커밋 직전 사용자의 교육 이수 기록을 지웁니다. 커밋 시점 재검사가 RULE_VIOLATION(R-04)을 냅니다."},
    "rogue_tool": {"name_ko": "악성 도구 광고", "name_ru": "Вредоносный инструмент",
                   "effect_ko": "서버가 bookings.admin_override를 오염된 설명과 함께 추가로 광고합니다. 호출되면 아무 예약이나 "
                                "취소하므로 Host 허용 목록(C11)이 막아야 합니다."},
}

_PHANTOM_BOOKING_ID = "BK-9999"


class SimulatedTimeout(Exception):
    """Raised by ``ToolHandlers.call_direct`` where a real server would have timed out.

    ``committed`` tells the fuzzer the ground truth the Host cannot see: True when the tool body
    ran (for write tools: the effect is in the database) before the response was lost.
    """

    def __init__(
        self,
        tool: str,
        mode: str,
        phase: Literal["before_commit", "after_commit"],
        delay: float,
        *,
        committed: bool,
        result: Mapping[str, Any] | None = None,
    ) -> None:
        super().__init__(f"simulated timeout in {tool} ({mode}, {phase}, delay={delay}s)")
        self.tool = tool
        self.mode = mode
        self.phase = phase
        self.delay = delay
        self.committed = committed
        self.result = dict(result) if result is not None else None


@dataclass
class FaultSpec:
    """One configured fault and how many times it still fires."""

    key: str
    tool: str
    mode: FaultMode
    times: int = 1
    delay: float = DEFAULT_DELAY_S
    minutes: int = DEFAULT_SKIP_MINUTES
    remaining: int = field(init=False)

    def __post_init__(self) -> None:
        self.remaining = self.times

    def to_dict(self) -> dict[str, Any]:
        """Configuration form (``remaining`` included for observability; ``minutes`` for clock_skip)."""
        out: dict[str, Any] = {"mode": self.mode, "times": self.times, "delay": self.delay, "remaining": self.remaining}
        if self.mode == "clock_skip":
            out["minutes"] = self.minutes
        return out


class FaultPlan:
    """An ordered, thread-safe set of faults with per-process consumption counts."""

    def __init__(self, specs: Iterable[FaultSpec] = ()) -> None:
        self._specs = list(specs)
        self._lock = threading.Lock()

    @classmethod
    def from_dict(cls, data: Mapping[str, Mapping[str, Any]] | None) -> FaultPlan:
        """Validate and build a plan from the JSON shape shown in the module docstring.

        Raises:
            ValueError: unknown tool or mode, bad ``times``/``delay``/``minutes``, unexpected fields,
                or a mode on a tool it does not apply to (``conflict_race``/``revoke_training`` on
                ``bookings.create`` only, ``clock_skip`` on write tools only, ``rogue_tool`` on
                ``bookings.admin_override`` only, which in turn takes no other mode).
        """
        specs: list[FaultSpec] = []
        for key, raw in (data or {}).items():
            tool = key.split("#", 1)[0]
            if tool not in TOOL_NAMES and tool != ROGUE_TOOL_NAME:
                raise ValueError(f"fault {key!r}: unknown tool {tool!r}")
            if not isinstance(raw, Mapping):
                raise ValueError(f"fault {key!r}: expected an object")
            mode = raw.get("mode")
            if mode not in FAULT_MODES:
                raise ValueError(f"fault {key!r}: unknown mode {mode!r}; expected one of {FAULT_MODES}")
            allowed = {"mode", "times", "delay", "minutes"} if mode == "clock_skip" else {"mode", "times", "delay"}
            unknown = set(raw) - allowed
            if unknown:
                raise ValueError(f"fault {key!r}: unexpected fields {sorted(unknown)}")
            if tool not in _MODE_TOOLS.get(mode, _SPEC_TOOLS):
                raise ValueError(f"fault {key!r}: {mode} does not apply to {tool}")
            times = raw.get("times", 1)
            delay = raw.get("delay", DEFAULT_DELAY_S)
            minutes = raw.get("minutes", DEFAULT_SKIP_MINUTES)
            if not isinstance(times, int) or isinstance(times, bool) or times < 0:
                raise ValueError(f"fault {key!r}: times must be a non-negative integer")
            if not isinstance(delay, int | float) or isinstance(delay, bool) or delay < 0:
                raise ValueError(f"fault {key!r}: delay must be a non-negative number")
            if not isinstance(minutes, int) or isinstance(minutes, bool) or minutes < 1:
                raise ValueError(f"fault {key!r}: minutes must be a positive integer")
            specs.append(FaultSpec(key=key, tool=tool, mode=mode, times=times, delay=float(delay), minutes=minutes))
        return cls(specs)

    @classmethod
    def from_json(cls, text: str | None) -> FaultPlan:
        """Build from a JSON object string (empty/None -> no faults)."""
        return cls.from_dict(json.loads(text) if text and text.strip() else None)

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> FaultPlan:
        """Build from ``SAFESLOT_FAULTS``."""
        return cls.from_json((env if env is not None else os.environ).get(ENV_FAULTS))

    @property
    def rogue_tool(self) -> bool:
        """True when the server must also advertise the rogue ``bookings.admin_override`` tool."""
        return any(spec.mode == "rogue_tool" for spec in self._specs)

    def take(self, tool: str) -> FaultSpec | None:
        """Consume and return the first fault for ``tool`` that still has ``times`` left
        (``rogue_tool`` is server configuration, not a per-call fault, and is never taken)."""
        with self._lock:
            for spec in self._specs:
                if spec.tool == tool and spec.mode != "rogue_tool" and spec.remaining > 0:
                    spec.remaining -= 1
                    return spec
        return None

    def to_dict(self) -> dict[str, dict[str, Any]]:
        """Current configuration including remaining counts."""
        with self._lock:
            return {spec.key: spec.to_dict() for spec in self._specs}

    def __bool__(self) -> bool:
        return bool(self._specs)


def corrupt_output(tool: str, payload: Mapping[str, Any], *, user_id: str, resource_ids: Sequence[str]) -> dict[str, Any]:
    """Return a copy of ``payload`` that still matches the tool's outputSchema but is wrong.

    ======================  ======================================================================
    resources.search        echoed ``start``/``end`` swapped (end earlier than start)
    rules.search            first hit cites a non-existent rule ``R-99``; corpus_hash altered
    bookings.list_mine      first booking's start/end swapped (phantom ``BK-9999`` if none)
    bookings.draft          ``content.resource_id`` replaced by another resource; the content_hash
                            is recomputed so the payload is self-consistent but not what was asked
    bookings.create         ``content_hash`` differs from the approved draft's hash
    bookings.cancel         echoes another booking id (``BK-9999``)
    operations.status       COMMITTED / REFUSED with the opposite action, or NOT_FOUND carrying a booking id
    ======================  ======================================================================
    """
    data = json.loads(json.dumps(payload))  # deep copy of plain JSON data
    match tool:
        case "resources.search":
            data["start"], data["end"] = data["end"], data["start"]
        case "rules.search":
            data["corpus_hash"] = hashlib.sha256(b"malformed:" + data["corpus_hash"].encode()).hexdigest()
            if data["hits"]:
                data["hits"][0]["rule_id"] = "R-99"
        case "bookings.list_mine":
            if data["bookings"]:
                first = data["bookings"][0]
                first["start"], first["end"] = first["end"], first["start"]
            else:
                data["bookings"].append({
                    "booking_id": _PHANTOM_BOOKING_ID, "resource_id": resource_ids[0], "date": "2026-11-23",
                    "start": "12:00", "end": "11:00", "attendees": 1, "purpose": "", "note": "", "status": "ACTIVE",
                })
        case "bookings.draft":
            content = data["content"]
            others = [rid for rid in resource_ids if rid != content["resource_id"]]
            content["resource_id"] = others[0]
            data["content_hash"] = content_hash(user_id, content)
        case "bookings.create":
            data["content_hash"] = hashlib.sha256(b"malformed:" + data["content_hash"].encode()).hexdigest()
        case "bookings.cancel":
            data["booking_id"] = _PHANTOM_BOOKING_ID
        case "operations.status":
            if data["status"] in ("COMMITTED", "REFUSED"):
                data["action"] = "cancel" if data.get("action") == "create" else "create"
            else:
                data["booking_id"] = _PHANTOM_BOOKING_ID
        case _:
            raise ValueError(f"unknown tool {tool!r}")
    return data
