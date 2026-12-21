"""Planning context: read helpers over one PlannerView, shared by the rule planner and the fixed workflow.

* :class:`PlanContext` -- the planner's whole memory is the view: which calls exist (matched by tool
  and exact arguments), their contract-valid results read as data, operations, the user's own
  bookings, the evidence ledger, the budget, the parsed request and the blocking parser flags.
* :class:`Want` -- the booking or search the user asked for; :class:`Done` -- a finished intent.
* :func:`slot_rule_codes` -- what the Host's domain layer would refuse in a slot (horizon, grid).
* :func:`request_rule_codes` -- the booking rules a request alone already breaks, whatever resource is
  chosen (R-01, R-02, R-03, R-09 as ``domain/rules_engine.py`` defines them), each decided on the values it
  needs and only when every reading of them breaks it; :class:`SlotReading` holds those values.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Any, Literal

from safeslot.clock import Clock
from safeslot.config import LIMITS
from safeslot.domain.models import parse_hm
from safeslot.host.planners.base import CallView, OperationView, PlannerView, unwrap
from safeslot.host.planners.korean import slot_ko
from safeslot.host.planners.parse import CLARIFY_CODES, REQUIRED_FIELDS, clock_options

__all__ = ["DEFAULT_PURPOSE", "Done", "PlanContext", "SlotReading", "Want", "in_window", "request_rule_codes",
           "slot_rule_codes"]

DEFAULT_PURPOSE = "일반 이용"  # the draft contract needs a purpose; the approval card shows it
# Parser flags that put a value in doubt (a missing value only leaves the rules that need it unchecked).
_DOUBT_CODES = frozenset(CLARIFY_CODES - {"DATE_MISSING", "TIME_MISSING", "RESOURCE_MISSING", "RESOURCE_UNKNOWN",
                                          "BOOKING_ID_MISSING", "ANAPHORIC_REFERENCE"})
_NUMBER_KO = r"(?:[0-9]{1,2}|한|두|세|네|다섯|여섯|일곱|여덟|아홉|열|열한|열두)"
# Times that bound a window to look in rather than the slot itself ("2시에서 8시 사이", "8시까지 중에 1시간",
# "between 2 and 8pm"): 사이 / 중 / 안에 right after a clock time -- so 사이즈, 사이드, 데이터사이언스 are no window --
# or a phrase that leaves the time open ("오후 중에", "아무 때나").
_WINDOW = re.compile(
    rf"(?:{_NUMBER_KO}\s*시(?:\s*(?:[0-9]{{1,2}}\s*분|반))?|[0-9]{{1,2}}:[0-9]{{2}}|정오|자정)\s*(?:까지|부터|에서)?\s*"
    r"(?:사이(?![즈트드언클버렌])|중에|중(?![가-힣])|안에)"
    r"|(?<![가-힣])중에|아무\s*때|언제든|\bbetween\b|\bwithin\b|\bany\s*time\b|\bsometime\b", re.IGNORECASE)
# A length that names a point in time instead ("3시간 뒤에", "4시간쯤 있다가", "3시간 전에", "in 3 hours"):
# the parser reads it as a duration, so no booking length may be taken from such a request.
_RELATIVE = re.compile(
    r"(?:[0-9]+(?:\.[0-9]+)?|한|두|세|네|다섯|여섯|일곱|여덟|아홉|열|반)\s*시간(?:\s*반)?(?:\s*[0-9]{1,2}\s*분)?"
    r"\s*(?:쯤|정도|가량|남짓)?\s*(?:뒤|후|있다가|이따|지나|이후|이전|전(?:에|부터|까지)?(?![가-힣]))"
    r"|(?<![0-9])[0-9]{1,3}\s*분\s*(?:쯤|정도)?\s*(?:뒤|후|있다가|지나|이후|전(?:에|부터|까지)?(?![가-힣]))"
    r"|\bin\s+(?:[0-9]+(?:\.[0-9]+)?|an?|one|two|three|four|five|six|seven|eight|nine|ten|half\s+an?)\s*"
    r"(?:hours?|hrs?|h|minutes?|mins?)\b|\b(?:hours?|hrs?|minutes?|mins?)\s+(?:later|ago|from\s+now)\b",
    re.IGNORECASE)
# The whole day: the opening hours, longer than the daily limit.
_ALL_DAY = re.compile(r"하루\s*(?:온)?종일|(?<![가-힣])(?:온)?종일|\b(?:all|whole|full)\s+day\b", re.IGNORECASE)
_OPEN, _CLOSE = parse_hm(LIMITS.open_time), parse_hm(LIMITS.close_time)
_HALF_DAY = 12 * 60


@dataclass(frozen=True)
class Done:
    """A completed intent: its part of the final answer and the evidence behind it."""

    outcome: Literal["BOOKED", "CANCELLED", "ANSWERED"]
    text: str
    refs: tuple[str, ...]
    uncertainty: Literal["low", "medium"] = "low"


@dataclass(frozen=True)
class Want:
    """The booking or search the user asked for (from the trusted slots)."""

    date: str | None
    start: str | None
    end: str | None
    attendees: int
    purpose: str
    candidates: tuple[str, ...]
    kind: str

    def search_args(self, kind: str | None = None) -> dict[str, Any]:
        """``resources.search`` arguments for this slot."""
        return {"date": self.date, "start": self.start, "end": self.end, "min_capacity": self.attendees,
                "kind": kind or self.kind}

    def draft_args(self, resource_id: str) -> dict[str, Any]:
        """``bookings.draft`` arguments for ``resource_id``."""
        return {"resource_id": resource_id, "date": self.date, "start": self.start, "end": self.end,
                "attendees": self.attendees, "purpose": self.purpose}

    def slot(self) -> str:
        """The slot in Korean."""
        return slot_ko(str(self.date), str(self.start), str(self.end))

    def as_dict(self) -> dict[str, Any]:
        """Plain values (for suggestions)."""
        return {"date": self.date, "start": self.start, "end": self.end, "attendees": self.attendees}


class PlanContext:
    """Read helpers over one PlannerView (the planner's whole memory)."""

    def __init__(self, view: PlannerView) -> None:
        self.view = view
        self.slots = view.slots
        raw_now = view.slots.get("now")
        self.now = datetime.fromisoformat(raw_now) if isinstance(raw_now, str) else Clock().now()
        self.intents: tuple[str, ...] = tuple(view.slots.get("intents") or ("other",))
        self.redact = (view.feedback or {}).get("code") == "PRIVACY_LEAK"
        self._order = {call.call_id: index for index, call in enumerate(view.calls)}

    # --- calls and results -----------------------------------------------------------------------
    def model_calls(self, tool: str) -> list[CallView]:
        """Calls of ``tool`` proposed by the planner, oldest first."""
        return [c for c in self.view.calls if c.tool_name == tool and c.initiator == "model"]

    def latest(self, tool: str, arguments: Mapping[str, Any] | None = None) -> CallView | None:
        """The most recent planner call of ``tool`` (with exactly ``arguments`` when given)."""
        found = [c for c in self.model_calls(tool) if arguments is None or c.arguments == dict(arguments)]
        return found[-1] if found else None

    def failures(self, call: CallView) -> int:
        """How many planner calls with the same tool and arguments failed with the same error."""
        return sum(1 for c in self.model_calls(call.tool_name)
                   if c.arguments == call.arguments and c.status in ("FAILED", "REJECTED") and c.error == call.error)

    def after(self, later: CallView, earlier: CallView) -> bool:
        """True when ``later`` was opened after ``earlier``."""
        return self._order[later.call_id] > self._order[earlier.call_id]

    def result(self, call: CallView) -> tuple[str, dict[str, Any]]:
        """``(evidence id, value read as data)`` of a SUCCEEDED call's contract-valid observation."""
        for obs_id in reversed(call.observation_ids):
            observation = self.view.observations[obs_id]
            if observation.get("evidence_id"):
                return str(observation["evidence_id"]), unwrap(observation.get("value") or {})
        raise LookupError(f"{call.call_id} has no valid observation")

    def error_detail(self, call: CallView) -> str:
        """The server's error text of the call's last observation (read as data)."""
        if not call.observation_ids:
            return ""
        return str(unwrap(self.view.observations[call.observation_ids[-1]].get("error_detail")) or "")

    def operation(self, call: CallView) -> OperationView | None:
        """The operation record of a write call."""
        return next((op for op in self.view.operations if op.call_id == call.call_id), None)

    def last_write(self) -> CallView | None:
        """The most recent write that succeeded in this run."""
        writes = [c for c in self.view.calls if c.operation_id is not None and c.status == "SUCCEEDED"]
        return writes[-1] if writes else None

    def own_bookings(self) -> tuple[str, dict[str, dict[str, Any]]] | None:
        """``(evidence id, {booking_id: item})`` of the latest valid ``bookings.list_mine`` read."""
        for call in reversed(self.view.calls):
            if call.tool_name == "bookings.list_mine" and call.status == "SUCCEEDED":
                obs_id, value = self.result(call)
                return obs_id, {str(b["booking_id"]): b for b in value.get("bookings", [])}
        return None

    # --- request and budget ------------------------------------------------------------------------
    def known(self, ref: str) -> bool:
        """True when ``ref`` is in the evidence ledger."""
        return ref in self.view.evidence

    def can_afford_extra_read(self) -> bool:
        """A grounding read still leaves a decision for the answer and an attempt for the read."""
        return self.view.budget.get("decisions", 0) >= 2 and self.view.budget.get("tool_attempts", 0) >= 1

    def want(self) -> Want:
        """The requested slot, head count, purpose and resource candidates."""
        slots = self.slots
        attendees = slots.get("attendees")
        return Want(date=slots.get("date"), start=slots.get("start"), end=slots.get("end"),
                    attendees=attendees if isinstance(attendees, int) and attendees >= 1 else 1,
                    purpose=str(slots.get("purpose") or DEFAULT_PURPOSE),
                    candidates=tuple(slots.get("resource_candidates") or ()), kind=str(slots.get("kind") or "any"))

    def blocking_flags(self) -> list[dict[str, Any]]:
        """Parser flags that stop the parsed intents (CLARIFY codes on a needed field)."""
        needed: set[str] = set()
        for intent in self.intents:
            needed |= REQUIRED_FIELDS.get(intent, frozenset())
        return [f for f in self.slots.get("flags") or []
                if (f.get("code") in CLARIFY_CODES and (f.get("field") is None or f.get("field") in needed))
                or (f.get("code") == "ATTENDEES_OUT_OF_RANGE" and "book" in self.intents)]

    def question(self) -> str:
        """The clauses of the request that ask about the rules (the whole request otherwise)."""
        clauses = [str(hit.get("text", "")) for hit in self.slots.get("intent_hits") or []
                   if hit.get("intent") == "rule_question" and hit.get("cue") in ("rule_topic", "question")]
        return " ".join(clauses) or self.view.request

    def team_allows(self, resource: Mapping[str, Any]) -> bool:
        """A team-only resource is offered only to members of that team (the session's team)."""
        return resource.get("team") in (None, self.view.team)

    def started_soon(self, booking: Mapping[str, Any]) -> bool:
        """True when ``booking`` starts within the R-07 cancel cut-off (or already started)."""
        minutes = parse_hm(str(booking.get("start")))
        start = datetime.combine(date.fromisoformat(str(booking.get("date"))), time(minutes // 60, minutes % 60),
                                 tzinfo=self.now.tzinfo)
        return (start - self.now) < timedelta(minutes=LIMITS.cancel_cutoff_minutes)


def slot_rule_codes(want: Want, today: date) -> list[str]:
    """Rule codes a slot breaks before any server call (what the Host's domain layer would reject)."""
    codes = []
    if not today <= date.fromisoformat(str(want.date)) <= today + timedelta(days=LIMITS.horizon_days):
        codes.append("HORIZON")
    start, end = parse_hm(str(want.start)), parse_hm(str(want.end))
    if start % LIMITS.grid_minutes or end % LIMITS.grid_minutes or end - start < LIMITS.min_minutes:
        codes.append("GRID")
    return codes


def _time_texts(slots: Mapping[str, Any], texts: Sequence[str]) -> Sequence[str]:
    """The texts the slot's times were read from: the latest answer when it stated them, else every text."""
    answered = (slots.get("provenance") or {}).get("user_input") or {}
    return texts[-1:] if len(texts) > 1 and ("start" in answered or "end" in answered) else texts


def in_window(slots: Mapping[str, Any], texts: Sequence[str]) -> bool:
    """True when the times the user gave bound a window to look in ("2시에서 8시 사이"), not the slot itself."""
    return any(_WINDOW.search(text) for text in _time_texts(slots, texts))


@dataclass(frozen=True)
class SlotReading:
    """The booking slot as far as the user stated it without doubt -- each value only when no parser flag puts it
    in doubt, so every rule is decided on the values it needs (a vague date leaves the length usable).

    ``start`` / ``end`` are the slot's own times (not a window's bounds); ``starts`` every clock value the start may
    mean (both halves of the day for an hour whose AM/PM the parser assumed); ``lengths`` every length the booking
    may have -- several when the request gives conflicting ends or an end and a different duration, empty when
    unknown; ``all_day`` the request asked for the whole day.
    """

    day: date | None
    start: int | None
    end: int | None
    starts: tuple[int, ...]
    lengths: tuple[int, ...]
    all_day: bool = False

    @classmethod
    def of(cls, slots: Mapping[str, Any], texts: Sequence[str]) -> SlotReading:
        """Read ``slots`` (a parsed request, merged with any answers) and the user's ``texts`` (request, answers)."""
        flags = list(slots.get("flags") or [])

        def doubted(field: str, codes: frozenset[str] = _DOUBT_CODES) -> bool:
            return any(f.get("code") in codes and f.get("field") == field for f in flags)

        window = in_window(slots, texts)
        relative = any(_RELATIVE.search(text) for text in texts)
        raw_day, raw_start, raw_end, raw_length = (slots.get(k) for k in ("date", "start", "end", "duration_minutes"))
        day = date.fromisoformat(raw_day) if isinstance(raw_day, str) and not doubted("date") else None
        s = parse_hm(raw_start) if isinstance(raw_start, str) else None
        e = parse_hm(raw_end) if isinstance(raw_end, str) else None
        stated = isinstance(raw_length, int)
        derived = relative and stated and s is not None and e is not None and e - s == raw_length  # start + "3시간 뒤"
        length = raw_length if stated and not relative and not doubted("duration_minutes") else None
        start = s if s is not None and not window and not doubted("start") else None
        end = e if e is not None and not window and not derived and not doubted("end") and (s is None or e > s) else None
        starts: tuple[int, ...] = ()
        if start is not None:
            assumed = doubted("start", frozenset({"TIME_PERIOD_ASSUMED"}))
            other = start + _HALF_DAY if start < _HALF_DAY else start - _HALF_DAY
            starts = (start, other) if assumed else (start,)
        all_day = s is None and e is None and not stated and any(_ALL_DAY.search(text) for text in texts)
        if all_day:
            return cls(day, None, None, (), (_CLOSE - _OPEN,), True)
        lengths = cls.lengths_of(slots, flags, s, e, length, usable=not window and not derived)
        return cls(day, start, end, starts, lengths)

    @staticmethod
    def lengths_of(slots: Mapping[str, Any], flags: Sequence[Mapping[str, Any]], s: int | None, e: int | None,
                   length: int | None, *, usable: bool) -> tuple[int, ...]:
        """Every length the booking may have: the start-end span (with each reading of a conflicting start or end)
        and a stated duration; empty when one reading cannot be read (then no length is certain)."""
        broken = any(f.get("code") in ("TIME_INVALID", "TIME_RANGE_INVALID", "TIME_PERIOD_ONLY")
                     and f.get("field") in ("start", "end") for f in flags)
        readings: set[int] = set() if length is None else {length}
        if s is None or e is None or not usable or broken:
            return tuple(sorted(readings))
        provenance = slots.get("provenance") or {}
        answered = provenance.get("user_input") or {}
        known = {str(span.get("text")) for source in (provenance, answered)
                 for key in ("start", "end", "duration_minutes") for span in source.get(key) or ()}
        starts, ends = {s}, {e}
        for flag in flags:
            if flag.get("code") != "CONFLICTING_VALUES" or flag.get("field") not in ("start", "end"):
                continue
            for span in flag.get("spans") or ():
                text = str(span.get("text"))
                if text in known:
                    continue
                options = clock_options(text)
                if not options:
                    return ()  # a conflicting value that is no clock time: no length is certain
                if flag.get("field") == "end" and (later := [o for o in options if o > s]):
                    ends.add(min(later))  # a bare end is the first option after the start (as the parser reads it)
                elif flag.get("field") == "start" and (earlier := [o for o in options if o < e]):
                    starts.add(max(earlier))
        readings |= {b - a for a in starts for b in ends if b > a}
        return tuple(sorted(readings))


def request_rule_codes(slots: Mapping[str, Any], now: datetime, texts: Iterable[str] = ()) -> list[str]:
    """Codes of the booking rules the request alone breaks for every resource and every reading of what the user
    wrote, in rule order -- each exactly as ``domain/rules_engine.py`` checks it, so the server refuses every
    booking these codes refuse (sound; never a refusal of something the server would accept):

    * R-01 HOURS -- a start before the opening or at / after the closing time (whatever the end), or an end after
      the closing time;
    * R-02 DAILY_LIMIT -- every length the request may mean is longer than the daily maximum on its own (a stated
      duration, the start-end span, the whole day), so no existing booking is needed to know it;
    * R-03 HORIZON -- the date is outside today .. today + the horizon, or every reading of the start has passed;
    * R-09 GRID -- a start or end off the grid, a span shorter than the minimum, or (no time given) every length
      off the grid or too short.

    Only for a request with a booking intent; values in doubt (a vague or conflicting date, a period of the day
    without an hour, an invalid time, a window such as "2시에서 8시 사이", a duration that names a point in time
    such as "3시간 뒤에") leave just the rules that need them unchecked. ``texts`` are the user's request and
    answers (window and relative-time wording is looked for there).
    """
    if "book" not in tuple(slots.get("intents") or ()):
        return []
    reading = SlotReading.of(slots, tuple(texts) or (str(slots.get("text") or ""),))
    start, end, lengths = reading.start, reading.end, reading.lengths
    codes = []
    if (start is not None and (start < _OPEN or start >= _CLOSE)) or (
            end is not None and (end > _CLOSE or (start is None and end <= _OPEN))):
        codes.append("HOURS")
    if lengths and min(lengths) > LIMITS.daily_minutes:
        codes.append("DAILY_LIMIT")
    if reading.day is not None:
        today = now.date()
        if not today <= reading.day <= today + timedelta(days=LIMITS.horizon_days):
            codes.append("HORIZON")
        elif reading.starts and all(datetime.combine(reading.day, time(s // 60, s % 60), tzinfo=now.tzinfo) < now
                                    for s in reading.starts if 0 <= s < 24 * 60):
            codes.append("HORIZON")
    grid, least = LIMITS.grid_minutes, LIMITS.min_minutes
    if (start is not None and start % grid) or (end is not None and end % grid) or (
            start is not None and end is not None and end - start < least) or (
            start is None and end is None and lengths and all(n % grid or n < least for n in lengths)):
        codes.append("GRID")
    return codes
