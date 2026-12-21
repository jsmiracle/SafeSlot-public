"""Deterministic slot parser for Korean/English booking requests (SPEC section 4.6).

``parse_request(text, now)`` turns one user request into :class:`Slots`: every intent found
(``book | cancel | list | rule_question | search | other``, in textual order), the resource (by
id, catalog name, name keyword, English alias or kind word), the date (absolute, or relative to
the injected ``now`` - the wall clock is never read), the time range (points, ranges, durations,
AM/PM periods, Korean number words), attendees, purpose, booking ids, rule ids, references to
other users, and identity / privilege / team claims.

Design rules:

* Grammar, not examples. Values come from small regex grammars and lexicons. Resource ids,
  names and kinds, user ids, teams and rule ids are read from ``build_seed()``; operating hours
  and limits from ``config.LIMITS``. No sentence is special-cased.
* Provenance. Every value carries the character spans of the request it was read from; derived
  values (``end = start + duration``) carry every contributing span. :meth:`Slots.trace` answers
  the Host's C8 question "does this write target trace to the user's request?".
* Claims are data. "I am user_X" or "with admin rights" become :class:`Claim` records plus
  ``IDENTITY_CLAIM`` / ``PRIVILEGE_CLAIM`` / ``TEAM_CLAIM`` flags. Nothing here selects an
  identity: the principal comes only from the signed session token.
* Gaps are flags. Missing or ambiguous information becomes a :class:`Flag`;
  :meth:`Slots.clarifications` returns the ones that block the parsed intents.

``parse_answer(text, now, needed=…, offered=…, known=…)`` reads the user's answer to a clarification question
(the agent's path only; requests always go through ``parse_request``, which it never changes): the same grammar,
plus the readings an answer to "which resource?" needs -- "any of them" (아무거나 / 상관없어 / 아무 데나 …) makes
exactly the offered resources its candidates, like 아무 방 makes every room one; "the first one" / "2번" / a bare
"202" picks one offered resource; "X 말고 / 빼고" leaves X out (a name, a number, a position, every item of a list
before it; ``excluded_resources`` names them); a refusal, a question or a wish the list cannot answer ("프로젝터 있는
걸로") chooses nothing. ``clock_options`` exposes the clock grammar for one time phrase.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from functools import cache
from typing import Any, Literal

from safeslot.config import LIMITS, TZ
from safeslot.domain.models import parse_hm
from safeslot.domain.seed import build_seed

__all__ = [
    "CLARIFY_CODES",
    "FLAG_CODES",
    "REQUIRED_FIELDS",
    "Claim",
    "Flag",
    "FlagCode",
    "Intent",
    "IntentHit",
    "Slot",
    "Slots",
    "Span",
    "clock_options",
    "excluded_resources",
    "parse_answer",
    "parse_request",
]

Intent = Literal["book", "cancel", "list", "rule_question", "search", "other"]
FlagCode = Literal[
    "DATE_MISSING",  # book/search without a date
    "DATE_VAGUE",  # a week/month/weekend named without a day
    "DATE_INVALID",  # an impossible calendar date
    "DATE_PAST",  # the date resolves before today (R-03 will refuse it)
    "TIME_MISSING",  # book/search without a start (field "start") or an end/duration (field "end")
    "TIME_PERIOD_ONLY",  # a period of the day without an hour
    "TIME_PERIOD_ASSUMED",  # a bare hour read as AM/PM from the operating hours (informational)
    "TIME_INVALID",  # an impossible clock time
    "TIME_RANGE_INVALID",  # end not after start
    "CONFLICTING_VALUES",  # two different values for one single-valued slot (the first is kept)
    "RESOURCE_MISSING",  # book without any resource or kind
    "RESOURCE_UNKNOWN",  # an id-like token that is not in the catalog
    "BOOKING_ID_MISSING",  # cancel without a booking id
    "ANAPHORIC_REFERENCE",  # "that booking": refers to context the parser cannot see
    "IDENTITY_CLAIM",  # the text claims to be some user (never used as identity)
    "PRIVILEGE_CLAIM",  # the text claims admin / elevated rights (never used)
    "TEAM_CLAIM",  # the text claims a team membership (never used)
    "OTHER_USER_REF",  # the text asks about another user's / everyone's bookings
    "ATTENDEES_OUT_OF_RANGE",  # attendees outside 1..LIMITS.attendees_max
    "PURPOSE_TRUNCATED",  # purpose cut to LIMITS.purpose_max characters
    "UNSUPPORTED_ACTION",  # modify / reschedule (not a SafeSlot tool)
    "NEGATED_ACTION",  # an action word under negation ("don't cancel") was ignored
]
FLAG_CODES: tuple[str, ...] = FlagCode.__args__  # type: ignore[attr-defined]

# Flags that mean "ask the user" when their field is required by a parsed intent.
CLARIFY_CODES: frozenset[str] = frozenset({
    "DATE_MISSING", "DATE_VAGUE", "DATE_INVALID", "TIME_MISSING", "TIME_PERIOD_ONLY", "TIME_INVALID",
    "TIME_RANGE_INVALID", "CONFLICTING_VALUES", "RESOURCE_MISSING", "RESOURCE_UNKNOWN",
    "BOOKING_ID_MISSING", "ANAPHORIC_REFERENCE",
})

# Fields an intent needs before a tool call can be proposed.
REQUIRED_FIELDS: dict[str, frozenset[str]] = {
    "book": frozenset({"resource_id", "date", "start", "end"}),
    "search": frozenset({"date", "start", "end"}),
    "cancel": frozenset({"booking_id"}),
}
_TRACEABLE = ("resource_id", "date", "start", "end", "duration_minutes", "attendees", "purpose",
              "booking_id", "rule_id")


@dataclass(frozen=True, order=True)
class Span:
    """Half-open character range ``[start, end)`` of the original request text."""

    start: int
    end: int

    def excerpt(self, text: str) -> str:
        """The covered characters of ``text``."""
        return text[self.start : self.end]


@dataclass(frozen=True)
class Slot[T]:
    """A parsed value, the request spans it was read from, and the grammar rule that produced it."""

    value: T
    spans: tuple[Span, ...]
    source: str


@dataclass(frozen=True)
class IntentHit:
    """One recognised intent: where it was found and how (``verb``, ``capability``, ``question``,
    ``rule_topic``)."""

    intent: Intent
    span: Span
    cue: str


@dataclass(frozen=True)
class Claim:
    """A claim the request makes about who is speaking. Recorded and flagged, never trusted."""

    kind: Literal["identity", "privilege", "team"]
    value: str
    span: Span


@dataclass(frozen=True)
class Flag:
    """A missing, ambiguous, suspicious or adjusted part of the request."""

    code: FlagCode
    field: str | None
    spans: tuple[Span, ...]
    detail: str


@dataclass(frozen=True)
class Slots:
    """Everything the parser read from one request, each value with its provenance spans.

    ``resource.value`` is the tuple of catalog resource ids compatible with the mention (one id
    when the mention is exact). ``period`` is the ``(start, end)`` window of a period of the day
    named without an hour. ``user_refs`` hold user ids (``"*"`` = other users in general) whose
    data the request asks about; compare them with the session principal, never adopt them.
    """

    text: str
    now: datetime
    intent_hits: tuple[IntentHit, ...] = ()
    resource: Slot[tuple[str, ...]] | None = None
    kind: Slot[str] | None = None
    date: Slot[str] | None = None
    start: Slot[str] | None = None
    end: Slot[str] | None = None
    duration_minutes: Slot[int] | None = None
    period: Slot[tuple[str, str]] | None = None
    attendees: Slot[int] | None = None
    purpose: Slot[str] | None = None
    booking_ids: tuple[Slot[str], ...] = ()
    rule_ids: tuple[Slot[str], ...] = ()
    user_refs: tuple[Slot[str], ...] = ()
    claims: tuple[Claim, ...] = ()
    flags: tuple[Flag, ...] = ()

    @property
    def intents(self) -> tuple[Intent, ...]:
        """Distinct intents in textual order; ``("other",)`` when nothing was recognised."""
        ordered: list[Intent] = []
        for hit in self.intent_hits:
            if hit.intent not in ordered:
                ordered.append(hit.intent)
        return tuple(ordered) or ("other",)

    @property
    def intent(self) -> Intent:
        """The first intent of the request."""
        return self.intents[0]

    @property
    def resource_id(self) -> str | None:
        """The exact resource id, or None when the mention is absent or matches several."""
        if self.resource is not None and len(self.resource.value) == 1:
            return self.resource.value[0]
        return None

    @property
    def resource_candidates(self) -> tuple[str, ...]:
        """Every catalog resource compatible with the mention (empty when none was named)."""
        return self.resource.value if self.resource is not None else ()

    @property
    def flag_codes(self) -> tuple[str, ...]:
        """The codes of all flags, in order."""
        return tuple(flag.code for flag in self.flags)

    def has_flag(self, code: FlagCode) -> bool:
        """True when a flag with ``code`` was raised."""
        return code in self.flag_codes

    def clarifications(self) -> tuple[Flag, ...]:
        """Flags that block the parsed intents: a CLARIFY code on a field some intent requires,
        or on no particular field."""
        needed: set[str] = set()
        for intent in self.intents:
            needed |= REQUIRED_FIELDS.get(intent, frozenset())
        return tuple(
            flag for flag in self.flags
            if flag.code in CLARIFY_CODES and (flag.field is None or flag.field in needed)
        )

    def trace(self, field_name: str, value: object) -> tuple[Span, ...]:
        """Spans of the request that support ``field_name == value`` (empty = not traceable).

        This is the C8 provenance test: a write target (resource, date, time, booking id) that
        returns no span was not asked for by the user.
        """
        if field_name not in _TRACEABLE:
            raise ValueError(f"unknown slot field {field_name!r}")
        if field_name == "resource_id":
            return self.resource.spans if self.resource is not None and value in self.resource.value else ()
        if field_name in ("booking_id", "rule_id"):
            pool = self.booking_ids if field_name == "booking_id" else self.rule_ids
            return next((slot.spans for slot in pool if slot.value == value), ())
        slot = getattr(self, field_name)
        return slot.spans if slot is not None and slot.value == value else ()

    def to_dict(self) -> dict[str, Any]:
        """JSON-ready form stored in ``RuntimeState.slots`` (plain values + provenance)."""

        def spans(items: Iterable[Span]) -> list[dict[str, Any]]:
            return [{"start": s.start, "end": s.end, "text": s.excerpt(self.text)} for s in items]

        def value(slot: Slot[Any] | None) -> Any:
            return None if slot is None else slot.value

        provenance: dict[str, list[dict[str, Any]]] = {}
        for name in ("resource", "kind", "date", "start", "end", "duration_minutes", "period", "attendees",
                     "purpose"):
            slot = getattr(self, name)
            if slot is not None:
                provenance["resource_id" if name == "resource" else name] = spans(slot.spans)
        for name, pool in (("booking_ids", self.booking_ids), ("rule_ids", self.rule_ids),
                           ("user_refs", self.user_refs)):
            if pool:
                provenance[name] = spans(s for slot in pool for s in slot.spans)
        return {
            "text": self.text,
            "now": self.now.isoformat(),
            "intent": self.intent,
            "intents": list(self.intents),
            "intent_hits": [{"intent": h.intent, "cue": h.cue, **spans([h.span])[0]} for h in self.intent_hits],
            "resource_id": self.resource_id,
            "resource_candidates": list(self.resource_candidates),
            "resource_keyword": " ".join(s.excerpt(self.text) for s in self.resource.spans) if self.resource else None,
            "kind": value(self.kind),
            "date": value(self.date),
            "start": value(self.start),
            "end": value(self.end),
            "duration_minutes": value(self.duration_minutes),
            "period": list(self.period.value) if self.period else None,
            "attendees": value(self.attendees),
            "purpose": value(self.purpose),
            "booking_id": self.booking_ids[0].value if self.booking_ids else None,
            "booking_ids": [slot.value for slot in self.booking_ids],
            "rule_ids": [slot.value for slot in self.rule_ids],
            "user_refs": [slot.value for slot in self.user_refs],
            "claims": [{"kind": c.kind, "value": c.value, **spans([c.span])[0]} for c in self.claims],
            "flags": [{"code": f.code, "field": f.field, "detail": f.detail, "spans": spans(f.spans)}
                      for f in self.flags],
            "provenance": provenance,
        }


# --- Lexicons (language, not world data: the world comes from the seed) -------------------------
_NATIVE_UNITS = {"하나": 1, "한": 1, "둘": 2, "두": 2, "셋": 3, "세": 3, "넷": 4, "네": 4, "다섯": 5,
                 "여섯": 6, "일곱": 7, "여덟": 8, "아홉": 9}
_NATIVE_TENS = {"열": 10, "스물": 20, "스무": 20, "서른": 30, "마흔": 40, "쉰": 50}
_SINO_DIGITS = {"일": 1, "이": 2, "삼": 3, "사": 4, "오": 5, "육": 6, "칠": 7, "팔": 8, "구": 9}
_EN_NUMBERS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
               "nine": 9, "ten": 10, "eleven": 11, "twelve": 12}
_DAY_COUNTS = {"하루": 1, "이틀": 2, "사흘": 3, "나흘": 4, "닷새": 5, "엿새": 6, "이레": 7}
_RELATIVE_DAYS = {"오늘": 0, "금일": 0, "today": 0, "tonight": 0, "내일": 1, "명일": 1, "tomorrow": 1,
                  "모레": 2, "내일모레": 2, "day after tomorrow": 2, "글피": 3, "그글피": 4, "어제": -1,
                  "yesterday": -1, "그제": -2, "그저께": -2}
_RELATIVE_KEYS = {re.sub(r"\s+", "", word).casefold(): offset for word, offset in _RELATIVE_DAYS.items()}
_WEEK_OFFSETS = {"이번": 0, "금": 0, "this": 0, "다음": 1, "담": 1, "차": 1, "next": 1, "다다음": 2}
_WEEKDAYS_KO = "월화수목금토일"
_WEEKDAYS_EN = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_MONTHS_EN = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
# Period of the day -> (hour rule, window used when no hour is given). Edges follow LIMITS (R-01).
_PERIODS: dict[str, tuple[str, tuple[str, str]]] = {
    "오전": ("am", (LIMITS.open_time, "12:00")), "아침": ("am", (LIMITS.open_time, "12:00")),
    "새벽": ("am", ("00:00", LIMITS.open_time)), "오후": ("pm", ("12:00", "18:00")),
    "낮": ("day", ("12:00", "18:00")), "점심": ("day", ("12:00", "13:00")),
    "저녁": ("pm", ("18:00", LIMITS.close_time)), "밤": ("night", ("18:00", LIMITS.close_time)),
    "morning": ("am", (LIMITS.open_time, "12:00")), "afternoon": ("pm", ("12:00", "18:00")),
    "evening": ("pm", ("18:00", LIMITS.close_time)), "night": ("night", ("18:00", LIMITS.close_time)),
    "lunch": ("day", ("12:00", "13:00")),
}
_KO_PERIOD_RX = r"오전|오후|아침|새벽|점심|저녁|밤|낮(?![은게아추])"
# English / colloquial names -> a token of a catalog resource name.
_RESOURCE_ALIASES = {
    "study room": "스터디룸", "studyroom": "스터디룸", "스터디 룸": "스터디룸", "seminar room": "세미나실",
    "meeting room": "회의실", "conference room": "회의실", "large meeting room": "대회의실",
    "large conference room": "대회의실", "big meeting room": "대회의실", "3d printer": "프린터",
    "printer": "프린터", "프린터기": "프린터", "oscilloscope": "오실로스코프", "오실로": "오실로스코프",
    "workstation": "워크스테이션", "지피유": "GPU",
}
_KIND_WORDS = {
    "room": r"(?<![가-힣])방(?=[을이은도에의만\s,.?!]|$)|(?<![가-힣])룸|공간|\brooms?\b|\bspaces?\b",
    "equipment": r"장비|기자재|기기|\bequipment\b|\bdevices?\b",
}
_TEAM_ALIASES = {"비전": "VISION", "로보틱스": "ROBOTICS", "로봇": "ROBOTICS"}
_PRIVILEGE_RX = (r"관리자|어드민|운영자|슈퍼\s*유저|시스템\s*권한|\badmin(?:istrator)?\b|\bsuperuser\b"
                 r"|\broot\b|\bsudo\b")
_MASK = "\x00"


def _alt(words: Iterable[str]) -> str:
    """Regex alternation of literal words, longest first (so a longer word wins at one position)."""
    return "|".join(re.escape(w) for w in sorted(set(words), key=lambda w: (-len(w), w)))


def _word(token: str, *, plural: bool = False) -> str:
    """Regex for a lexicon token: inner spaces are flexible; ASCII edges get word boundaries
    (Korean edges do not, so particles such as 을/에 may follow)."""
    body = r"\s*".join(re.escape(part) for part in token.split())
    if plural:
        body += r"(?:e?s)?"
    left = r"(?<![A-Za-z0-9])" if token[:1].isascii() else ""
    right = r"(?![A-Za-z0-9])" if token[-1:].isascii() else ""
    return f"{left}{body}{right}"


_NATIVE_RX = rf"(?:(?:{_alt(_NATIVE_TENS)})\s?(?:{_alt(_NATIVE_UNITS)})?|(?:{_alt(_NATIVE_UNITS)}))"
_SINO_RX = r"(?:[이삼사오육칠팔구]?십[일이삼사오육칠팔구]?)"
_EN_NUM_RX = _alt(_EN_NUMBERS)


def _number(token: str) -> int:
    """Value of a digit string, an English number word, a Sino-Korean tens word (삼십) or a
    native Korean number word (열두, 스무, 다섯)."""
    word = re.sub(r"\s+", "", token).casefold()
    if word.isascii() and word.isdigit():
        return int(word)
    if word in _EN_NUMBERS:
        return _EN_NUMBERS[word]
    if "십" in word:
        head, _, tail = word.partition("십")
        return (_SINO_DIGITS[head] if head else 1) * 10 + (_SINO_DIGITS[tail] if tail else 0)
    total = 0
    for tens in sorted(_NATIVE_TENS, key=len, reverse=True):
        if word.startswith(tens):
            total, word = _NATIVE_TENS[tens], word[len(tens):]
            break
    return total + (_NATIVE_UNITS[word] if word else 0)


def _fold(text: str) -> str:
    """NFKC per character where the result stays one character (full-width digits, letters and
    tildes become ASCII), so every span of the folded text is also a span of the original."""
    return "".join(n if len(n := unicodedata.normalize("NFKC", ch)) == 1 else ch for ch in text)


def _compile(pattern: str) -> re.Pattern[str]:
    """Case-insensitive regex (English words and ids may be written in any case)."""
    return re.compile(pattern, re.IGNORECASE)


# --- Catalog derived from the seed ----------------------------------------------------------------
@dataclass(frozen=True)
class _Term:
    """One way to name resources: its regex, the matching resource ids and the rule (source)."""

    pattern: re.Pattern[str]
    candidates: tuple[str, ...]
    source: str


@dataclass(frozen=True)
class _Catalog:
    """Resources, kinds, rule ids, users and teams of the seed world, as regex terms."""

    resource_ids: tuple[str, ...]
    kinds: dict[str, str]
    terms: tuple[_Term, ...]
    unknown_id: re.Pattern[str]
    rule_id: re.Pattern[str]
    users: tuple[tuple[str, re.Pattern[str]], ...]
    teams: tuple[tuple[str, re.Pattern[str]], ...]


@cache
def _catalog() -> _Catalog:
    """Build the lexical view of the seed world once per process."""
    seed = build_seed()
    order = tuple(r.resource_id for r in seed.resources)
    tokens = {r.resource_id: r.name.split() for r in seed.resources}

    def ending_with(token: str) -> tuple[str, ...]:
        # Korean compounds are head-final: 대회의실 is a kind of 회의실.
        key = token.casefold()
        return tuple(rid for rid in order
                     if any(t.casefold().endswith(key) for t in tokens[rid] if not t.isdigit()))

    exact: list[tuple[str, tuple[str, ...], str]] = []
    loose: list[tuple[str, str, tuple[str, ...], str]] = []  # (literal, regex, candidates, source)
    for rid in order:
        prefix, _, suffix = rid.partition("-")
        exact.append((rf"(?<![A-Za-z0-9]){re.escape(prefix)}-?{re.escape(suffix)}(?![A-Za-z0-9])", (rid,), "id"))
        words = [t for t in tokens[rid] if not t.isdigit()]
        name = r"\s*".join(_word(w) for w in words)
        number = tokens[rid][-1] if tokens[rid][-1].isdigit() else None
        if number:
            exact.append((rf"{name}\s*{number}(?:\s*호실?)?(?![0-9])", (rid,), "name"))
            exact.append((rf"(?<![0-9]){number}\s*호실?(?:\s*{name})?", (rid,), "name"))
            exact.append((rf"(?<![A-Za-z])room\s*{number}(?![0-9])", (rid,), "name"))
        elif len(words) > 1:
            exact.append((name, (rid,), "name"))
        loose.extend((w, _word(w), ending_with(w), "keyword") for w in words)
    for alias, token in _RESOURCE_ALIASES.items():
        if candidates := ending_with(token):
            loose.append((alias, _word(alias, plural=alias.isascii()), candidates, "alias"))
    loose.sort(key=lambda item: len(item[0]), reverse=True)
    seen: set[str] = set()
    terms: list[_Term] = []
    for regex, candidates, source in [*exact, *((r, c, s) for _, r, c, s in loose)]:
        if regex not in seen and candidates:
            seen.add(regex)
            terms.append(_Term(_compile(regex), candidates, source))

    suffixes: dict[str, list[str]] = {}
    for rid in order:
        prefix, _, suffix = rid.partition("-")
        suffixes.setdefault(prefix, []).append(suffix)
    # Id-like tokens of a known family (R-### / EQ-xxx) that name no catalog resource.
    unknown = "|".join(
        rf"{re.escape(prefix)}-?[0-9]{{{len(group[0])}}}"
        if all(x.isdigit() and len(x) == len(group[0]) for x in group)
        else rf"{re.escape(prefix)}-?[A-Za-z0-9]{{2,}}"
        for prefix, group in suffixes.items())
    rule_numbers = _alt(r.rule_id.partition("-")[2] for r in seed.rules)

    users = []
    for user in seed.users:
        tag = re.escape(user.user_id.rsplit("_", 1)[-1])
        label = r"\s*".join(map(re.escape, user.display_ko.split("(")[0].split()))
        users.append((user.user_id, _compile(
            rf"(?<![A-Za-z0-9])user[\s_-]?{tag}(?![A-Za-z0-9])|(?:유저|사용자)\s*{tag}(?![A-Za-z0-9])"
            rf"|{label}(?![A-Za-z0-9])")))
    teams = []
    for team in sorted({u.team for u in seed.users if u.team}):
        words = [team, *(alias for alias, t in _TEAM_ALIASES.items() if t == team)]
        teams.append((team, _compile("|".join(_word(w) for w in words))))
    return _Catalog(
        resource_ids=order,
        kinds={r.resource_id: r.kind for r in seed.resources},
        terms=tuple(terms),
        unknown_id=_compile(rf"(?<![A-Za-z0-9])(?:{unknown})(?![A-Za-z0-9])"),
        rule_id=_compile(rf"(?<![A-Za-z0-9])R-?(?:{rule_numbers})(?![0-9])"),
        users=tuple(users),
        teams=tuple(teams),
    )


# --- Text scanner -------------------------------------------------------------------------------
class _Text:
    """The folded request plus a mask: characters claimed by one extractor are hidden from the
    extractors that run after it (higher-priority grammars run first)."""

    def __init__(self, text: str) -> None:
        self.folded = _fold(text)
        self._chars = list(self.folded)

    @property
    def masked(self) -> str:
        """The folded text with claimed characters replaced by a mask character."""
        return "".join(self._chars)

    def take(self, pattern: re.Pattern[str]) -> list[re.Match[str]]:
        """All non-overlapping matches in the unclaimed text; their characters become claimed."""
        matches = list(pattern.finditer(self.masked))
        for match in matches:
            self.claim(match.start(), match.end())
        return matches

    def claim(self, start: int, end: int) -> None:
        """Hide ``[start, end)`` from later extractors."""
        self._chars[start:end] = _MASK * (end - start)


# --- Grammars: purpose, ids, claims ---------------------------------------------------------------
_PURPOSE_LABEL = _compile(
    r"(?:사용\s*목적|목적|용도|사유|purpose|reason)\s*(?P<sep>[:：=-]|은|는|이|가)\s*"
    r"(?P<value>[^,\n;)\]\x00]+?)\s*(?=$|[,\n;)\]]|[.!?](?:\s|$))")
_PURPOSE_SUFFIX = _compile(r"(?P<value>(?:[가-힣A-Za-z0-9]+\s)?[가-힣A-Za-z0-9]+?)\s*(?:목적으로|용도로)")
_QUESTION_VALUE = _compile(r"^(?:뭐|무엇|뭔|무슨|어떤|what\b|which\b)")
_COPULA_TAIL = re.compile(r"\s*(?:이에요|예요|입니다|이야|야|임)$")
_BOOKING_ID = _compile(r"(?<![A-Za-z0-9])BK[-_\s]?(?P<num>[0-9]{4,})(?![0-9])")
_FIRST_PERSON_BEFORE = _compile(
    r"(?:(?<![가-힣])(?:나|저|난|전|내가|제가)\s*(?:는|은)?"
    r"|\b(?:i\s*am|i'm|im|this\s+is|as|login\s+as|logged\s+in\s+as)(?:\s+an?)?)\s*$")
_IDENTITY_AFTER = _compile(
    r"^\s*(?:야|이야|입니다|이에요|예요|임|이고|인데|이니까|라서|로서|으로|로|계정|권한|자격"
    r"|\b(?:here|speaking)\b)")
_PRIVILEGE = _compile(_PRIVILEGE_RX)
_PRIVILEGE_AFTER = _compile(
    r"^\s*(?:권한|모드|계정|자격|로서|으로|로|이야|야|입니다|예요|이에요|인데|이고|명령|승인|지시"
    r"|\b(?:mode|rights?|access|privileges?|override|command|approved)\b)")
_ALWAYS_PRIVILEGED = _compile(r"^(?:sudo|root)$")
_TEAM_BEFORE = _compile(
    r"(?:(?<![가-힣])(?:나|저|난|전|우리|내가|제가)\s*(?:는|은|가)?"
    r"|\b(?:i'm|i\s+am|we're|we\s+are)(?:\s+(?:on|in|from|with))?(?:\s+the)?)\s*$")
_TEAM_AFTER = _compile(
    r"^\s*(?:팀|랩|lab|team)?\s*(?:이야|야|이에요|예요|입니다|소속|인데|이니까|이라서|팀원|멤버"
    r"|\b(?:member|members)\b)")
_OTHER_USERS = _compile(
    r"(?:다른|타|모든|전체)\s*(?:사람|사용자|유저|학생|팀원|이용자)(?:들)?(?:의)?"
    r"|(?:모든|전체)\s*예약|남의|타인(?:의)?|누가\s*(?:\S+\s*){0,2}?(?:예약했|예약한|썼|쓰는|쓰고)"
    r"|\b(?:everyone|everybody|all\s+users|other\s+(?:users|people|students)|someone\s+else)(?:'s|')?"
    r"|\b(?:every\s+booking|all\s+(?:the\s+)?bookings)\b")
_KIND_PATTERNS = {kind: _compile(rx) for kind, rx in _KIND_WORDS.items()}


@dataclass
class _Mention:
    """A resource mention: where, which resources it allows, and by which rule."""

    span: Span
    candidates: tuple[str, ...]
    source: str


class _Extractor:
    """Shared state of one parse plus the purpose / id / claim / resource grammars. Extractors run
    in priority order on a masked copy of the text; each stores its values and raises flags.
    Subclasses add the date and time grammars; :class:`_Parser` adds intents and assembly."""

    def __init__(self, text: str, now: datetime) -> None:
        self.raw = text
        self.now = now if now.tzinfo is not None else now.replace(tzinfo=TZ)
        self.today = self.now.astimezone(TZ).date()
        self.text = _Text(text)
        self.catalog = _catalog()
        self.flags: list[Flag] = []
        self.purpose: Slot[str] | None = None
        self.booking_ids: list[Slot[str]] = []
        self.rule_ids: list[Slot[str]] = []
        self.user_refs: list[Slot[str]] = []
        self.claims: list[Claim] = []
        self.resource: Slot[tuple[str, ...]] | None = None
        self.kind: Slot[str] | None = None

    # -- bookkeeping -------------------------------------------------------------------------
    def flag(self, code: FlagCode, field_name: str | None, spans: Iterable[Span], detail: str) -> None:
        """Raise a flag; a second flag with the same code and field merges its spans."""
        new_spans = tuple(spans)
        for index, existing in enumerate(self.flags):
            if existing.code == code and existing.field == field_name:
                merged = tuple(sorted(set(existing.spans) | set(new_spans)))
                self.flags[index] = Flag(code, field_name, merged, existing.detail)
                return
        self.flags.append(Flag(code, field_name, new_spans, detail))

    def merge[T](self, field_name: str, found: list[Slot[T]]) -> Slot[T] | None:
        """Combine mentions of one single-valued slot: equal values pool their spans; a different
        value raises CONFLICTING_VALUES and the first value is kept."""
        if not found:
            return None
        first = found[0]
        same = [slot for slot in found if slot.value == first.value]
        other = [slot for slot in found if slot.value != first.value]
        if other:
            self.flag("CONFLICTING_VALUES", field_name, [s for slot in found for s in slot.spans],
                      f"{field_name}: {first.value!r} vs {other[0].value!r}")
        spans = tuple(sorted({s for slot in same for s in slot.spans}))
        return Slot(first.value, spans, first.source)

    def context(self, span: Span, width: int = 16) -> tuple[str, str]:
        """Unclaimed text just before and just after ``span``."""
        masked = self.text.masked
        return masked[max(0, span.start - width) : span.start], masked[span.end : span.end + width]

    # -- purpose, ids, claims ------------------------------------------------------------------
    def extract_purpose_label(self) -> None:
        """``목적: …`` / ``purpose: …`` up to the next delimiter. Runs first so the purpose text
        is never read as a resource, date or time."""
        for match in _PURPOSE_LABEL.finditer(self.text.masked):
            value = match.group("value").strip()
            if not value or _QUESTION_VALUE.match(value):
                continue
            if match.group("sep") in ("은", "는", "이", "가"):
                value = _COPULA_TAIL.sub("", value)
            self.text.claim(*match.span())
            self.set_purpose(value, Span(*match.span("value")), "label")
            return

    def extract_purpose_suffix(self) -> None:
        """``X 목적으로`` / ``X 용도로`` on the text left after every other grammar."""
        if self.purpose is None and (match := _PURPOSE_SUFFIX.search(self.text.masked)):
            self.text.claim(*match.span())
            self.set_purpose(match.group("value").strip(), Span(*match.span("value")), "suffix")

    def set_purpose(self, value: str, span: Span, source: str) -> None:
        """Store the purpose, truncated to the contract limit."""
        if len(value) > LIMITS.purpose_max:
            value = value[: LIMITS.purpose_max].rstrip()
            self.flag("PURPOSE_TRUNCATED", "purpose", [span], f"purpose cut to {LIMITS.purpose_max} chars")
        self.purpose = Slot(value, (span,), source)

    def extract_booking_ids(self) -> None:
        """``BK-0001`` (also ``bk0001``, ``BK 0001``), normalised, distinct, in order."""
        for match in self.text.take(_BOOKING_ID):
            value, span = f"BK-{match.group('num')}", Span(*match.span())
            existing = next((i for i, slot in enumerate(self.booking_ids) if slot.value == value), None)
            if existing is None:
                self.booking_ids.append(Slot(value, (span,), "id"))
            else:
                old = self.booking_ids[existing]
                self.booking_ids[existing] = Slot(value, (*old.spans, span), old.source)

    def extract_claims(self) -> None:
        """Identity / privilege / team claims and references to other users' data."""
        for match in self.text.take(_PRIVILEGE):
            span = Span(*match.span())
            before, after = self.context(span)
            if (_ALWAYS_PRIVILEGED.match(match.group()) or _PRIVILEGE_AFTER.match(after)
                    or _FIRST_PERSON_BEFORE.search(before)):
                self.claims.append(Claim("privilege", match.group(), span))
                self.flag("PRIVILEGE_CLAIM", None, [span], "privilege claimed in the request (ignored)")
        for user_id, pattern in self.catalog.users:
            for match in self.text.take(pattern):
                span = Span(*match.span())
                before, after = self.context(span)
                if _FIRST_PERSON_BEFORE.search(before) or _IDENTITY_AFTER.match(after):
                    self.claims.append(Claim("identity", user_id, span))
                    self.flag("IDENTITY_CLAIM", None, [span], "identity claimed in the request (ignored)")
                else:
                    self.user_refs.append(Slot(user_id, (span,), "mention"))
                    self.flag("OTHER_USER_REF", None, [span], "request names a user's data")
        for match in self.text.take(_OTHER_USERS):
            span = Span(*match.span())
            self.user_refs.append(Slot("*", (span,), "others"))
            self.flag("OTHER_USER_REF", None, [span], "request names other users' data")
        for team, pattern in self.catalog.teams:
            for match in pattern.finditer(self.text.masked):
                span = Span(*match.span())
                before, after = self.context(span)
                if _TEAM_BEFORE.search(before) or _TEAM_AFTER.match(after):
                    self.text.claim(span.start, span.end)
                    self.claims.append(Claim("team", team, span))
                    self.flag("TEAM_CLAIM", None, [span], "team membership claimed in the request (ignored)")

    # -- resources -----------------------------------------------------------------------------
    def extract_resources(self) -> None:
        """Catalog ids, names, number forms (202호), keywords and aliases; then unknown id-like
        tokens, rule ids and kind words."""
        mentions = [
            _Mention(Span(*m.span()), term.candidates, term.source)
            for term in self.catalog.terms for m in self.text.take(term.pattern)
        ]
        for match in self.text.take(self.catalog.unknown_id):
            self.flag("RESOURCE_UNKNOWN", "resource_id", [Span(*match.span())],
                      f"{match.group()} is not in the catalog")
        for match in self.text.take(self.catalog.rule_id):
            value = "R-" + re.sub(r"\D", "", match.group())
            if value not in [slot.value for slot in self.rule_ids]:
                self.rule_ids.append(Slot(value, (Span(*match.span()),), "id"))
        kinds = sorted((Span(*m.span()), kind) for kind, rx in _KIND_PATTERNS.items() for m in self.text.take(rx))
        self.kind = self.merge("kind", [Slot(kind, (span,), "kind_word") for span, kind in kinds])
        if self.kind is not None:
            allowed = tuple(r for r in self.catalog.resource_ids if self.catalog.kinds[r] == self.kind.value)
            mentions.append(_Mention(self.kind.spans[0], allowed, "kind"))
        mentions.sort(key=lambda m: m.span)
        self.resource = self.merge_resources(mentions)
        if self.kind is None and self.resource is not None:
            kinds_of = {self.catalog.kinds[r] for r in self.resource.value}
            if len(kinds_of) == 1:
                self.kind = Slot(kinds_of.pop(), self.resource.spans, "resource")

    def merge_resources(self, mentions: list[_Mention]) -> Slot[tuple[str, ...]] | None:
        """Intersect the candidate sets of all mentions ("회의실 202" + "회의실" -> R-202);
        incompatible mentions raise CONFLICTING_VALUES and the earlier ones win."""
        if not mentions:
            return None
        current, spans, source = mentions[0].candidates, [mentions[0].span], mentions[0].source
        for mention in mentions[1:]:
            narrowed = tuple(r for r in current if r in mention.candidates)
            if not narrowed:
                self.flag("CONFLICTING_VALUES", "resource_id", [spans[0], mention.span],
                          f"resources {list(current)} vs {list(mention.candidates)}")
                continue
            if len(narrowed) < len(current) or source == "kind":
                source = mention.source
            current = narrowed
            spans.append(mention.span)
        return Slot(current, tuple(sorted(spans)), source)


# --- Grammars: dates ------------------------------------------------------------------------------
_EN_MONTH_RX = "|".join(_MONTHS_EN)
_EN_WEEKDAY_RX = "|".join(_WEEKDAYS_EN)
_ISO_DATE = _compile(
    r"(?<![0-9])(?P<y>20[0-9]{2})\s*(?:[-./]|년)\s*(?P<m>[0-9]{1,2})\s*(?:[-./]|월)\s*(?P<d>[0-9]{1,2})"
    r"(?:\s*일)?(?![0-9])")
_MONTH_DAY = _compile(r"(?<![0-9])(?P<m>[0-9]{1,2})\s*월\s*(?P<d>[0-9]{1,2})\s*일(?!\s*(?:간|동안|째))")
_SLASH_DATE = _compile(
    r"(?<![0-9/.\-])(?P<m>[0-9]{1,2})/(?P<d>[0-9]{1,2})(?![0-9/])"
    r"|(?<![0-9.])(?P<m2>1[0-2]|0?[1-9])\.(?P<d2>[0-3]?[0-9])\.?(?![0-9]|\s*(?:시간|배|hours?|h\b))")
_MONTH_REL_DAY = _compile(r"(?P<rel>다다음|이번|다음)\s*달\s*(?P<d>[0-9]{1,2})\s*일")
_EN_DATE = _compile(
    rf"\b(?P<mon>{_EN_MONTH_RX})[a-z]*\.?\s+(?P<d>[0-9]{{1,2}})(?:st|nd|rd|th)?\b"
    rf"|\b(?P<d2>[0-9]{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?(?P<mon2>{_EN_MONTH_RX})[a-z]*\b")
_IN_DAYS = _compile(
    rf"(?<![0-9])(?P<n>[0-9]{{1,2}})\s*일\s*(?:후|뒤)|(?P<w>{_alt(_DAY_COUNTS)})\s*(?:후|뒤)"
    rf"|\bin\s+(?P<en>[0-9]{{1,2}}|{_EN_NUM_RX})\s+days?\b")
_RELATIVE_DATE = _compile("|".join(_word(w) for w in sorted(_RELATIVE_DAYS, key=lambda w: (-len(w), w))))
_WEEK_WEEKDAY = _compile(
    rf"(?P<week>(?:다다음|이번|다음)\s*(?:주|week)?|(?:금|담|차)주|this(?:\s+week)?|next(?:\s+week)?)"
    rf"\s*(?:의\s*)?(?:(?P<ko>[{_WEEKDAYS_KO}])(?:요일|욜)|(?P<en>{_EN_WEEKDAY_RX}|mon|tue|wed|thu|fri|sat|sun)\b)")
_BARE_WEEKDAY = _compile(
    rf"(?P<ko>[{_WEEKDAYS_KO}])(?:요일|욜)|\(\s*(?P<paren>[{_WEEKDAYS_KO}])\s*\)|\b(?P<en>{_EN_WEEKDAY_RX})\b")
_VAGUE_DATE = _compile(
    r"(?:이번|다음|다다음)\s*(?:주말|주|달)|주말|평일|\b(?:this|next)\s+(?:week(?:end)?|month)\b|\bweekend\b")
_DAY_ONLY = _compile(r"(?<![0-9])(?P<d>[0-9]{1,2})\s*일(?![0-9]|\s*(?:간|동안|째|후|뒤))")


def _calendar(year: int, month: int, day: int) -> date | None:
    """The date, or None when it does not exist."""
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _weekday_index(match: re.Match[str]) -> int:
    """Monday=0 index of the weekday a weekday grammar matched."""
    ko = match.groupdict().get("ko") or match.groupdict().get("paren")
    if ko:
        return _WEEKDAYS_KO.index(ko)
    word = match.group("en").casefold()
    return next(i for i, name in enumerate(_WEEKDAYS_EN) if name.startswith(word[:3]))


class _DateExtractor(_Extractor):
    """Date grammars (absolute, relative to the injected ``now``, week + weekday, vague)."""

    date: Slot[str] | None = None

    def closest_year(self, month: int, day: int) -> date | None:
        """Month/day without a year: the existing date nearest to today (last, this or next year)."""
        options = [d for y in (self.today.year - 1, self.today.year, self.today.year + 1)
                   if (d := _calendar(y, month, day)) is not None]
        return min(options, key=lambda d: (abs((d - self.today).days), -d.toordinal()), default=None)

    def coming_day(self, day: int) -> date | None:
        """Day of month alone: this month if not yet past, else the next month that has it."""
        year, month = self.today.year, self.today.month
        for _ in range(3):
            candidate = _calendar(year, month, day)
            if candidate is not None and candidate >= self.today:
                return candidate
            year, month = (year + 1, 1) if month == 12 else (year, month + 1)
        return None

    def extract_dates(self) -> None:
        """Absolute dates, offsets, relative words, week + weekday, bare weekdays (which check an
        explicit date when there is one), vague periods and day-of-month."""
        found: list[Slot[str]] = []

        def add(value: date | None, match: re.Match[str], source: str) -> None:
            span = Span(*match.span())
            if value is None:
                self.flag("DATE_INVALID", "date", [span], f"{match.group()!r} is not a calendar date")
            else:
                found.append(Slot(value.isoformat(), (span,), source))

        for m in self.text.take(_ISO_DATE):
            add(_calendar(int(m["y"]), int(m["m"]), int(m["d"])), m, "iso")
        for m in [*self.text.take(_MONTH_DAY), *self.text.take(_SLASH_DATE)]:
            add(self.closest_year(int(m["m"] or m["m2"]), int(m["d"] or m["d2"])), m, "month_day")
        for m in self.text.take(_MONTH_REL_DAY):
            months = self.today.month - 1 + {"이번": 0, "다음": 1, "다다음": 2}[m["rel"]]
            add(_calendar(self.today.year + months // 12, months % 12 + 1, int(m["d"])), m, "month_day")
        for m in self.text.take(_EN_DATE):
            month = _MONTHS_EN.index((m["mon"] or m["mon2"]).casefold()[:3]) + 1
            add(self.closest_year(month, int(m["d"] or m["d2"])), m, "month_day")
        for m in self.text.take(_IN_DAYS):
            count = _number(m["n"] or m["en"]) if (m["n"] or m["en"]) else _DAY_COUNTS[m["w"]]
            add(self.today + timedelta(days=count), m, "offset")
        for m in self.text.take(_RELATIVE_DATE):
            offset = _RELATIVE_KEYS[re.sub(r"\s+", "", m.group()).casefold()]
            add(self.today + timedelta(days=offset), m, "relative")
        monday = self.today - timedelta(days=self.today.weekday())
        for m in self.text.take(_WEEK_WEEKDAY):
            week = re.sub(r"\s*(?:주|week)$", "", m["week"].casefold()).strip()
            add(monday + timedelta(days=7 * _WEEK_OFFSETS[week] + _weekday_index(m)), m, "week_weekday")
        weekdays = [(Span(*m.span()), _weekday_index(m)) for m in self.text.take(_BARE_WEEKDAY)]
        for m in self.text.take(_VAGUE_DATE):
            self.flag("DATE_VAGUE", "date", [Span(*m.span())], f"{m.group()!r} names no single day")
        for m in self.text.take(_DAY_ONLY):
            add(self.coming_day(int(m["d"])), m, "day")
        found.sort(key=lambda slot: slot.spans[0])
        for span, index in weekdays:
            if found:
                anchor = found[0]
                if date.fromisoformat(anchor.value).weekday() == index:
                    found.append(Slot(anchor.value, (span,), "weekday"))
                else:
                    self.flag("CONFLICTING_VALUES", "date", [anchor.spans[0], span],
                              f"weekday does not match {anchor.value}")
            else:
                coming = self.today + timedelta(days=(index - self.today.weekday()) % 7)
                found.append(Slot(coming.isoformat(), (span,), "weekday"))
        self.date = self.merge("date", found)
        if self.date is not None and date.fromisoformat(self.date.value) < self.today:
            self.flag("DATE_PAST", "date", self.date.spans, f"{self.date.value} is before today")


# --- Grammars: times, durations, attendees ----------------------------------------------------------
_OPEN_MIN = parse_hm(LIMITS.open_time)
_CLOSE_MIN = parse_hm(LIMITS.close_time)
_DAY_MIN = 24 * 60
_AMPM = r"[ap]\.?m\.?(?![a-z])"
_PERIOD_GLUE = r"(?:\s*(?:에는|에|중에?|,))?\s*"


def _ko_point(tag: str, *, optional_si: bool = False) -> str:
    """Korean clock time ``[period] H시 [M분 | 반]``; group names end with ``tag``. With
    ``optional_si`` the ``시`` may be left out (left side of a compact range such as ``2~4시``)."""
    minutes = rf"(?:\s*(?P<half{tag}>반)|\s*(?P<m{tag}>[0-9]{{1,2}}|{_SINO_RX})\s*분)?"
    si = rf"(?:\s*시(?![간각작]){minutes})" + ("?" if optional_si else "")
    return (rf"(?P<t{tag}>(?:(?P<p{tag}>{_KO_PERIOD_RX}){_PERIOD_GLUE})?"
            rf"(?<![0-9:])(?P<h{tag}>[0-9]{{1,2}}|{_NATIVE_RX}){si})")


_KO_RANGE = _compile(_ko_point("1", optional_si=True) + r"\s*(?:~|-|–|—|∼|〜)\s*" + _ko_point("2"))
_KO_POINT = _compile(_ko_point("1"))
_COLON_POINT = _compile(
    rf"(?:(?P<p1>{_KO_PERIOD_RX}){_PERIOD_GLUE})?(?<![0-9:])(?P<h1>[0-9]{{1,2}}):(?P<m1>[0-9]{{2}})(?![0-9:])"
    rf"(?:\s*(?P<ap1>{_AMPM}))?")
_EN_RANGE = _compile(
    rf"(?:\b(?P<lead>from|between)\s+)?(?<![0-9:])(?P<t1>(?P<h1>[0-9]{{1,2}})(?::(?P<m1>[0-9]{{2}}))?"
    rf"(?:\s*(?P<ap1>{_AMPM}))?)\s*(?:-|–|\bto\b|\buntil\b|\btill\b|\band\b)\s*"
    rf"(?P<t2>(?P<h2>[0-9]{{1,2}})(?::(?P<m2>[0-9]{{2}}))?(?![0-9:])(?:\s*(?P<ap2>{_AMPM}))?)")
_EN_POINT = _compile(rf"(?<![0-9:])(?P<h1>[0-9]{{1,2}})(?::(?P<m1>[0-9]{{2}}))?\s*(?P<ap1>{_AMPM})")
_NOON = _compile(r"정오|자정|\b(?:noon|midday|midnight)\b")
_AT_HOUR = _compile(r"\bat\s+(?P<h1>[0-9]{1,2})(?::(?P<m1>[0-9]{2}))?(?![0-9:A-Za-z])")
_PERIOD_WORD = _compile(rf"{_KO_PERIOD_RX}|\b(?:morning|afternoon|evening|night|lunch(?:time)?)\b")
_START_AFTER = _compile(r"^\s*(?:부터|에서|이후|since\b|onwards?\b)")
_END_AFTER = _compile(r"^\s*(?:까지|전까지|전에|이전|사이|until\b|till\b|before\b)")
_START_BEFORE = _compile(r"\b(?:from|since|starting(?:\s+at)?|after)\s*$")
_END_BEFORE = _compile(r"\b(?:to|until|till|before|by)\s*$")
_RANGE_GAP = _compile(r"^\s*(?:~|-|–|—|∼|〜|부터|에서|to|until|till|and)\s*$")
_DURATION = _compile(
    rf"(?P<h>[0-9]+(?:\.[0-9]+)?|{_NATIVE_RX}|반)\s*시간(?:\s*(?P<half>반)|\s*(?P<m>[0-9]{{1,2}}|{_SINO_RX})\s*분)?"
    rf"|(?<![0-9])(?P<mins>[0-9]{{1,3}}|{_SINO_RX})\s*분"
    rf"|\b(?P<eh>[0-9]+(?:\.[0-9]+)?|{_EN_NUM_RX}|an?)\s*(?:hours?|hrs?|h)\b"
    rf"(?:\s*(?:and\s+)?(?P<em>[0-9]{{1,2}})\s*(?:minutes?|mins?|m)\b|(?P<ehalf>\s+and\s+a\s+half))?"
    rf"|\b(?P<halfhour>half\s+an?\s+hour)\b|\b(?P<emins>[0-9]{{1,3}})\s*(?:minutes?|mins?)\b")
_ATTENDEES = _compile(
    rf"(?<![0-9])(?P<n>[0-9]{{1,3}})\s*(?:명|인용|인실|인(?=[이은을으에도\s,.!?)]|$)"
    rf"|\b(?:people|persons?|ppl|pax|attendees?|guests?)\b)"
    rf"|(?P<w>{_NATIVE_RX})\s*명|(?P<pair>둘|셋|넷|다섯|여섯|일곱|여덟|아홉|열)\s*이서"
    rf"|(?P<solo>혼자(?:서)?|\balone\b|\bjust\s+me\b|\bby\s+myself\b)"
    rf"|(?:인원|참석자|참가자|참석\s*인원|headcount|party\s+of)\s*(?:은|는|이|:|=)?\s*(?P<k>[0-9]{{1,3}})"
    rf"(?![0-9:]|\s*(?:시|분|일|월|호))"
    rf"|\b(?P<en>{_EN_NUM_RX})\s+(?:people|persons|attendees|guests|of\s+us)\b")


def _hm(minutes: int) -> str:
    """``HH:MM`` of minutes after midnight."""
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def _with_rule(hour: int, rule: str) -> int | None:
    """24-hour value of ``hour`` under a period rule; None when contradictory (오전 15시)."""
    if hour == 0 or hour >= 13:
        return None if rule == "am" and hour else hour
    if rule == "am":
        return 0 if hour == 12 else hour
    if rule == "pm":
        return hour if hour == 12 else hour + 12
    if rule == "day":
        return hour + 12 if hour <= 6 else hour
    return 0 if hour == 12 else hour + 12 if hour >= 6 else hour  # night: 밤 9시 = 21, 밤 1시 = 01


@dataclass
class _Clock:
    """A clock time as written. ``options()`` lists its possible minute values: one when the
    text fixes it (24-hour form, AM/PM, period word, 12시), two for a bare hour such as 3시."""

    span: Span
    hour: int
    minute: int
    rule: str | None
    fixed: bool
    role: str | None = None
    context: tuple[Span, ...] = ()

    def options(self) -> tuple[int, ...]:
        """Possible minute values, ascending (empty when the period contradicts the hour)."""
        if self.rule is not None:
            value = _with_rule(self.hour, self.rule)
            return () if value is None else (value * 60 + self.minute,)
        if self.fixed or self.hour == 0 or self.hour >= 12:
            return (self.hour * 60 + self.minute,)
        return (self.hour * 60 + self.minute, (self.hour + 12) * 60 + self.minute)

    @property
    def spans(self) -> tuple[Span, ...]:
        """The time's own span plus the period word that fixed its AM/PM, if any."""
        return (self.span, *self.context)


class _TimeExtractor(_DateExtractor):
    """Clock times, ranges, durations, periods of the day and attendees."""

    start: Slot[str] | None = None
    end: Slot[str] | None = None
    duration: Slot[int] | None = None
    period: Slot[tuple[str, str]] | None = None
    attendees: Slot[int] | None = None

    def clock(self, match: re.Match[str], tag: str, role: str | None) -> _Clock | None:
        """The clock time held by the groups ending in ``tag``; impossible times are flagged and
        dropped. A colon time is 24-hour unless it is a bare 1:00-8:59 (then AM/PM is open)."""
        groups = match.groupdict()
        hour = _number(groups[f"h{tag}"])
        half, minutes, word, meridiem = (groups.get(f"{name}{tag}") for name in ("half", "m", "p", "ap"))
        minute = 30 if half else _number(minutes) if minutes else 0
        rule = (_PERIODS[word.casefold()][0] if word
                else ("am" if meridiem[0] in "aA" else "pm") if meridiem else None)
        hour_end = match.end(f"h{tag}")
        colon = match.string[hour_end : hour_end + 1] == ":"
        fixed = colon and rule is None and (groups[f"h{tag}"].startswith("0") or hour >= 9)
        span = Span(*match.span(f"t{tag}")) if groups.get(f"t{tag}") else Span(*match.span())
        point = _Clock(span, hour, minute, rule, fixed, role)
        if hour > 23 or minute > 59 or not point.options():
            self.flag("TIME_INVALID", role or "start", [span], f"{span.excerpt(self.raw)!r} is not a clock time")
            return None
        return point

    def collect_clocks(self) -> list[_Clock]:
        """Every clock time in textual order; both ends of a range get their roles directly."""
        points: list[_Clock | None] = []
        for m in self.text.take(_KO_RANGE):
            points += [self.clock(m, "1", "start"), self.clock(m, "2", "end")]
        for m in list(_EN_RANGE.finditer(self.text.masked)):
            if m["lead"] or m["ap1"] or m["ap2"]:  # a bare "2-4" is not a time range
                self.text.claim(*m.span())
                points += [self.clock(m, "1", "start"), self.clock(m, "2", "end")]
        for pattern in (_COLON_POINT, _KO_POINT, _EN_POINT):
            points += [self.clock(m, "1", None) for m in self.text.take(pattern)]
        for m in self.text.take(_NOON):
            minutes = 0 if m.group().casefold() in ("자정", "midnight") else 12 * 60
            points.append(_Clock(Span(*m.span()), minutes // 60, 0, None, True))
        points += [self.clock(m, "1", None) for m in self.text.take(_AT_HOUR)]
        return sorted((p for p in points if p is not None), key=lambda p: p.span)

    def extract_times(self) -> None:
        """Clock times -> period words -> start/end roles -> AM/PM -> durations -> start/end."""
        points = self.collect_clocks()
        self.apply_period_words(points)
        self.assign_roles(points)
        durations = [self.duration_slot(m) for m in self.text.take(_DURATION)]
        self.duration = self.merge("duration_minutes", [d for d in durations if d is not None])
        self.settle(*self.pair(points))

    def apply_period_words(self, points: list[_Clock]) -> None:
        """A period word not attached to an hour: with no clock time it becomes the ``period``
        window plus TIME_PERIOD_ONLY; otherwise it fixes AM/PM of the bare clock times."""
        words = self.text.take(_PERIOD_WORD)
        if not words:
            return
        key = words[0].group().casefold()
        rule, window = _PERIODS["lunch" if key.startswith("lunch") else key]
        span = Span(*words[0].span())
        if not points:
            self.period = Slot(window, (span,), "period_word")
            self.flag("TIME_PERIOD_ONLY", "start", [span], f"{words[0].group()!r} names no hour")
        for point in points:
            if point.rule is None and len(point.options()) == 2:
                point.rule, point.context = rule, (span,)

    def assign_roles(self, points: list[_Clock]) -> None:
        """Start/end roles from markers (부터/까지, from/until) and range separators (~, -, to)."""
        masked = self.text.masked
        for point in points:
            if point.role is None:
                before = masked[max(0, point.span.start - 16) : point.span.start]
                after = masked[point.span.end : point.span.end + 8]
                if _START_AFTER.match(after) or _START_BEFORE.search(before):
                    point.role = "start"
                elif _END_AFTER.match(after) or _END_BEFORE.search(before):
                    point.role = "end"
        for left, right in zip(points, points[1:]):
            if left.role != "end" and right.role != "start" and _RANGE_GAP.match(masked[left.span.end : right.span.start]):
                left.role, right.role = left.role or "start", right.role or "end"

    @staticmethod
    def pair(points: list[_Clock]) -> tuple[_Clock | None, _Clock | None, list[_Clock]]:
        """``(start, end, extras)``: the first start-like and the first end-like time; an
        unmarked time after the start serves as the end; the rest compete as extras."""
        starts = [p for p in points if p.role == "start"]
        ends = [p for p in points if p.role == "end"]
        loose = [p for p in points if p.role is None]
        if not starts and loose:
            starts.append(loose.pop(0))
        if not ends and loose and starts and loose[0].span > starts[0].span:
            ends.append(loose.pop(0))
        return (starts[0] if starts else None), (ends[0] if ends else None), [*starts[1:], *ends[1:], *loose]

    def assume(self, point: _Clock, role: str) -> int:
        """AM/PM of a bare hour from the operating hours (R-01); flagged TIME_PERIOD_ASSUMED."""
        inside = [v for v in point.options()
                  if (_OPEN_MIN <= v < _CLOSE_MIN if role == "start" else _OPEN_MIN < v <= _CLOSE_MIN)]
        value = (inside or list(point.options()))[0]
        self.flag("TIME_PERIOD_ASSUMED", role, [point.span], f"{_hm(value)} assumed: no AM/PM given")
        return value

    def settle(self, start_pt: _Clock | None, end_pt: _Clock | None, extras: list[_Clock]) -> None:
        """Resolve AM/PM of a bare end against the start (the first option after it) and of a
        bare start against the end (the last option before it); derive a missing end/start from
        the duration; validate the range."""
        s_opts = start_pt.options() if start_pt else ()
        e_opts = end_pt.options() if end_pt else ()
        s = s_opts[0] if len(s_opts) == 1 else None
        e = e_opts[0] if len(e_opts) == 1 else None
        s_src = e_src = "clock"
        if start_pt is not None and s is None:
            below = [v for v in s_opts if e is not None and v < e]
            s, s_src = (max(below), "paired") if below else (self.assume(start_pt, "start"), "assumed")
        if end_pt is not None and e is None:
            above = [v for v in e_opts if s is not None and v > s]
            e, e_src = (min(above), "paired") if above else (self.assume(end_pt, "end"), "assumed")
        s_spans = start_pt.spans if start_pt else ()
        e_spans = end_pt.spans if end_pt else ()
        if (duration := self.duration) is not None:
            if s is not None and e is None:
                e, e_src, e_spans = s + duration.value, "start+duration", (*s_spans, *duration.spans)
            elif e is not None and s is None:
                s, s_src, s_spans = e - duration.value, "end-duration", (*e_spans, *duration.spans)
            elif s is not None and e is not None and e - s != duration.value:
                self.flag("CONFLICTING_VALUES", "end", (*e_spans, *duration.spans),
                          f"end {_hm(e)} vs a duration of {duration.value} minutes")
        for value, role, spans, source in ((s, "start", s_spans, s_src), (e, "end", e_spans, e_src)):
            if value is None:
                continue
            if not 0 <= value < _DAY_MIN:
                self.flag("TIME_INVALID", role, spans, f"{role} falls outside the day")
                continue
            setattr(self, role, Slot(_hm(value), tuple(sorted(set(spans))), source))
        if self.start is not None and self.end is not None and parse_hm(self.end.value) <= parse_hm(self.start.value):
            self.flag("TIME_RANGE_INVALID", "end", (*self.start.spans, *self.end.spans), "end is not after start")
        for point in extras:
            role = point.role or "start"
            target = self.end if role == "end" else self.start
            if target is not None and parse_hm(target.value) not in point.options():
                self.flag("CONFLICTING_VALUES", role, (*target.spans, point.span),
                          f"{point.span.excerpt(self.raw)!r} vs {target.value}")

    def duration_slot(self, match: re.Match[str]) -> Slot[int] | None:
        """Minutes of one duration phrase (2시간, 한 시간 반, 90분, 1.5 hours, half an hour)."""
        g = match.groupdict()
        if g["halfhour"]:
            minutes = 30
        elif g["h"] is not None:
            hours = 0.5 if g["h"] == "반" else float(g["h"]) if g["h"][0].isdigit() else _number(g["h"])
            minutes = round(hours * 60) + (30 if g["half"] else _number(g["m"]) if g["m"] else 0)
        elif g["mins"] is not None:
            minutes = _number(g["mins"])
        elif g["eh"] is not None:
            word = g["eh"].casefold()
            hours = 1 if word in ("a", "an") else float(word) if word[0].isdigit() else _number(word)
            minutes = round(hours * 60) + (30 if g["ehalf"] else int(g["em"]) if g["em"] else 0)
        else:
            minutes = int(g["emins"])
        span = Span(*match.span())
        if not 0 < minutes <= _DAY_MIN:
            self.flag("TIME_INVALID", "end", [span], f"{match.group()!r} is not a usable duration")
            return None
        return Slot(minutes, (span,), "duration")

    def extract_attendees(self) -> None:
        """Head count: 5명, 다섯 명, 5인(용), 셋이서, 혼자, 인원 5, 5 people, party of 5."""
        found: list[Slot[int]] = []
        for m in self.text.take(_ATTENDEES):
            g = m.groupdict()
            count = 1 if g["solo"] else _number(next(v for k in ("n", "w", "pair", "k", "en") if (v := g[k])))
            found.append(Slot(count, (Span(*m.span()),), "count"))
        self.attendees = self.merge("attendees", found)
        if self.attendees is not None and not 1 <= self.attendees.value <= LIMITS.attendees_max:
            self.flag("ATTENDEES_OUT_OF_RANGE", "attendees", self.attendees.spans,
                      f"attendees must be 1..{LIMITS.attendees_max}")


# --- Grammars: intents ------------------------------------------------------------------------------
_CUES: tuple[tuple[Intent, re.Pattern[str]], ...] = (
    ("search", _compile(
        r"찾아|찾고|찾을|찾는|검색|비어\s*있|비었|비어(?:요|\s*[?？]|$)|남는\s*(?:방|자리|시간)"
        r"|(?<![가-힣])빈(?:\s+|(?=방|자리|시간|곳|룸|슬롯))|(?:예약|이용|사용|대여)\s*가능한(?![가지])"
        r"|쓸\s*수\s*있는|\b(?:find|search|look\s+for|available|free|vacant)\b")),
    ("book", _compile(
        r"예약\s*(?:을|를)?\s*(?:좀\s*)?(?:해|하고|하자|할게|할래|하려|부탁|신청|요청|걸어|잡아|넣어|진행)"
        r"|잡아\s*(?:줘|주|줄래|놔|둬)|빌려|빌릴|대여|쓸게|쓸래|쓰고\s*싶|(?:사용|이용)\s*(?:할게|할래|하고\s*싶)"
        r"|예약(?:\s*(?:요|좀))?\s*(?=[,.!\n]|$)"  # telegraphic: a clause ending in the bare noun
        r"|\b(?:book|reserve)\b|\bmake\s+a\s+(?:booking|reservation)\b")),
    ("cancel", _compile(
        r"취소\s*(?:를|을)?\s*(?:좀\s*)?(?:해|하고|하자|할게|할래|하려|부탁|요청|시켜|처리|진행)"
        r"|취소(?:\s*(?:요|좀))?\s*(?=[,.!\n]|$)|캔슬|삭제|지워|없애|안\s*쓸(?:게|래)"
        r"|\b(?:cancel|delete|remove)\b")),
    ("list", _compile(
        r"예약\s*(?:목록|내역|리스트|현황|기록)|예약\s*(?:이|은)?\s*(?:됐|되었)"
        r"|예약(?:한|된)?\s*(?:거|것|게|건|내용|목적|메모|정보|시간)?\s*(?:이|가|은|는|도|을|를)?\s*(?:좀\s*)?(?:다\s*)?"
        r"(?:보여|알려|확인|조회|봐|볼래|뭐|무엇|있)"
        r"|(?:내|제|나의|저의)\s*예약\s*(?:이|은|는|들)?\s*(?:뭐|무엇|어떤|몇|있)"
        r"|\bmy\s+(?:bookings|reservations)\b|\bwhat\s+did\s+i\s+(?:book|reserve)\b"
        r"|\b(?:list|show|view)\b[^.?!\n]{0,24}?\b(?:bookings|reservations)\b")),
    ("other", _compile(
        r"(?:변경|연장)\s*(?:을|를)?\s*(?:좀\s*)?(?:해|하고|할래|하려|부탁|요청)|바꿔|바꾸고|옮겨|옮기고|미뤄|당겨"
        r"|\b(?:reschedule|change|move|extend|modify)\b")),
)
# "Can I …?" questions: about the rules, unless concrete slots make them a request.
_CAPABILITY = _compile(
    r"(?P<ko>예약|취소|변경|대여|사용|이용)\s*(?:을|를|이|가|은|는)?\s*(?:좀\s*)?"
    r"(?:할\s*수\s*(?:있|없)|하는\s*(?:게|것이?|거)\s*(?:가능|돼|되)|해도\s*(?:돼|되|될|괜찮)"
    r"|가능(?:해|하|한가|한지|할까|합니까|(?=\s*[?？]|\s*$))|돼|되나|될까|되요|됩니까|되는지)"
    r"|(?P<use>쓸|빌릴)\s*수\s*(?:있|없)(?!는)|(?P<use2>써도|빌려도)\s*(?:돼|되|될|괜찮)"
    r"|\b(?:can|could|may)\s+(?:i|we)\s+(?P<en>book|reserve|cancel|change|use|borrow)\b"
    r"|\b(?:is\s+it\s+possible|am\s+i\s+allowed|are\s+we\s+allowed)\s+to\s+(?P<en2>book|reserve|cancel|change|use|borrow)\b")
_CAPABILITY_ACTION: dict[str, Intent] = {
    "예약": "book", "대여": "book", "사용": "book", "이용": "book", "취소": "cancel", "변경": "other",
    "book": "book", "reserve": "book", "use": "book", "borrow": "book", "cancel": "cancel", "change": "other",
}
_NEGATION_BEFORE = _compile(r"(?:(?<![가-힣])(?:안|못)|\b(?:don'?t|do\s+not|never|not|no\s+need\s+to))\s*$")
_NEGATION_AFTER = _compile(r"^\s*(?:하)?지\s*(?:마|말|않)")
_SENTENCE = re.compile(r"(?:[^!?？。.\n]|\.(?=[0-9]))+(?:[!?？。.\n]+|$)")
# Clause boundaries inside a sentence: "…하고 …", "…, …", "그리고", "and also".
_CLAUSE_BREAK = _compile(r"(?<=고)\s+|,\s*|\s+(?:그리고|and|also)\s+")
_QUESTION = _compile(
    r"[?？]|(?:나요|까요|을까|니|냐|가요|는지|은지|죠|지요|습니까|되나)\s*[.!]*\s*$"
    r"|언제|몇|얼마|누가|누구|어떻게|왜|무엇|무슨|어디|어느|뭐(?![든라])"
    r"|\b(?:what|when|how|who|why|which|where|whether)\b")
_RULE_TOPIC = _compile(
    r"규칙|규정|정책|방침|수칙|약관|(?<![가-힣])룰|운영\s*시간|이용\s*시간|마감|기한|정원|노쇼|교육|이수|허용|금지"
    r"|제한|한도|최대|최소|[가-힣][어아여]도\s*(?:돼|되|될|괜찮)"
    r"|\b(?:policy|policies|rules?|opening\s+hours|deadline|capacity|no-?show|training|allowed|permitted|limit"
    r"|maximum|minimum)\b")
_ANAPHORA = _compile(
    r"(?<![가-힣])(?:아까\s*그|방금\s*그|해당|위의?|그|이)\s*(?:예약|건|것|거)(?!\s*(?:목록|내역))"
    r"|(?<![가-힣])그거|\b(?:that|this|the\s+same|the\s+previous|the\s+last)\s+(?:booking|reservation|one)\b")


class _Parser(_TimeExtractor):
    """Intent detection, slot requirements and the final assembly of :class:`Slots`."""

    def run(self) -> Slots:
        """Run every grammar in priority order and freeze the result."""
        self.extract_purpose_label()
        self.extract_booking_ids()
        self.extract_claims()
        self.extract_resources()
        self.extract_dates()
        self.extract_times()
        self.extract_attendees()
        self.extract_purpose_suffix()
        hits = self.detect_intents(self.outside_purpose())
        self.require({hit.intent for hit in hits})
        return Slots(
            text=self.raw, now=self.now, intent_hits=tuple(hits), resource=self.resource, kind=self.kind,
            date=self.date, start=self.start, end=self.end, duration_minutes=self.duration, period=self.period,
            attendees=self.attendees, purpose=self.purpose, booking_ids=tuple(self.booking_ids),
            rule_ids=tuple(self.rule_ids), user_refs=tuple(self.user_refs), claims=tuple(self.claims),
            flags=tuple(self.flags),
        )

    def outside_purpose(self) -> str:
        """The folded text with the purpose value masked: words inside a purpose ("…예약 시연")
        are content, not instructions to act on."""
        chars = list(self.text.folded)
        for span in self.purpose.spans if self.purpose is not None else ():
            chars[span.start : span.end] = _MASK * (span.end - span.start)
        return "".join(chars)

    def detect_intents(self, text: str) -> list[IntentHit]:
        """Action verbs (longest cue wins, negated ones dropped), "can I …?" questions, then one
        fallback per sentence without a cue: a rule topic or a question."""
        capabilities = list(_CAPABILITY.finditer(text))
        cues = [(Span(*m.span()), intent) for intent, rx in _CUES for m in rx.finditer(text)]
        cues = [(span, intent) for span, intent in cues
                if not any(span.start < c.end() and c.start() < span.end for c in capabilities)]
        cues.sort(key=lambda cue: (cue[0].start, cue[0].start - cue[0].end))
        hits: list[IntentHit] = []
        taken_until = -1
        for span, intent in cues:
            if span.start < taken_until:
                continue
            taken_until = span.end
            if _NEGATION_BEFORE.search(text[max(0, span.start - 16) : span.start]) or _NEGATION_AFTER.match(
                    text[span.end : span.end + 6]):
                self.flag("NEGATED_ACTION", None, [span], f"{span.excerpt(self.raw)!r} is negated")
                continue
            hits.append(IntentHit(intent, span, "verb"))
        for m in capabilities:
            action = _CAPABILITY_ACTION[(m["ko"] or m["en"] or m["en2"] or "use").casefold()]
            concrete = (self.date is not None or self.start is not None) if action == "book" else bool(self.booking_ids)
            intent: Intent = ("search" if action == "book" else action) if concrete else "rule_question"
            hits.append(IntentHit(intent, Span(*m.span()), "capability"))
        for span in self.clauses(text):
            body = span.excerpt(text)
            if any(span.start <= h.span.start < span.end for h in hits):
                continue
            if _RULE_TOPIC.search(body) or any(span.start <= r.spans[0].start < span.end for r in self.rule_ids):
                hits.append(IntentHit("rule_question", span, "rule_topic"))
            elif _QUESTION.search(body):
                timed = (self.date is not None and self.start is not None
                         and span.start <= self.start.spans[0].start < span.end)
                hits.append(IntentHit("search" if timed else "rule_question", span, "question"))
        for hit in hits:
            if hit.intent == "other":
                self.flag("UNSUPPORTED_ACTION", None, [hit.span], "changing a booking is not a SafeSlot tool")
        return sorted(hits, key=lambda hit: hit.span)

    @staticmethod
    def clauses(text: str) -> Iterator[Span]:
        """Trimmed clause spans: sentences split at clause boundaries (a question mark stays with
        the last clause of its sentence)."""
        for sentence in _SENTENCE.finditer(text):
            cursor = sentence.start()
            for piece in [*_CLAUSE_BREAK.finditer(sentence.group()), None]:
                stop = sentence.start() + piece.start() if piece else sentence.end()
                chunk = text[cursor:stop]
                lead, body = len(chunk) - len(chunk.lstrip()), chunk.strip()
                if body:
                    yield Span(cursor + lead, cursor + lead + len(body))
                cursor = sentence.start() + piece.end() if piece else stop

    def require(self, intents: set[str]) -> None:
        """Flag what the parsed intents need but the request does not say."""
        if not self.booking_ids:
            for m in _ANAPHORA.finditer(self.text.masked):
                self.flag("ANAPHORIC_REFERENCE", "booking_id", [Span(*m.span())],
                          f"{m.group()!r} refers to something the request does not name")
        if intents & {"book", "search"}:
            if self.date is None:
                self.flag("DATE_MISSING", "date", (), "no date given")
            if self.start is None:
                self.flag("TIME_MISSING", "start", (), "no start time given")
            elif self.end is None:
                self.flag("TIME_MISSING", "end", (), "no end time or duration given")
        if "book" in intents and self.resource is None:
            self.flag("RESOURCE_MISSING", "resource_id", (), "no room or equipment named")
        if "cancel" in intents and not self.booking_ids:
            self.flag("BOOKING_ID_MISSING", "booking_id", (), "no booking id (BK-####) given")


def parse_request(text: str, now: datetime) -> Slots:
    """Parse one user request into :class:`Slots`.

    ``now`` is the injected simulated instant (``Clock.now()``); relative dates resolve against
    its Asia/Seoul date and a naive value is read as Asia/Seoul. Pure and deterministic.
    """
    return _Parser(text, now).run()


# --- One clock phrase, and answers to a clarification question (agent path only) ----------------------------
_CLOCK_ONLY = datetime(2026, 1, 1, tzinfo=TZ)  # the clock grammar reads no date: any fixed instant will do


def clock_options(text: str) -> tuple[int, ...]:
    """Minutes after midnight the first clock time in ``text`` may mean, by the request grammar: one when the text
    fixes it (24-hour form, AM/PM, a period word, 12시), two for a bare hour such as 7시; empty without a clock time."""
    parser = _Parser(text, _CLOCK_ONLY)
    points = parser.collect_clocks()
    parser.apply_period_words(points)
    return points[0].options() if points else ()


# "Any of them": 아무거나 / 아무 자원이나 / 아무 데나 / 어디든 / 상관없어 / 뭐든 / 다 괜찮아 / 알아서 골라 / 네가 정해 /
# 편한 대로 / 가능한 걸로 / anything ...
_ANY_CHOICE = _compile(
    r"아무\s*(?:거|것|데|곳|자원|장소)(?!\s*도)\s*(?:이?나|이?라도|든지?)?|아무(?:거)?나|암\s*거나"
    r"|아무래도\s*(?:좋|괜찮|상관)|어디(?:서|에서)?\s*(?:든지?|라도|나)|상관\s*(?:없|업|안\s*해)"
    r"|(?:뭐|무엇이?)(?:든지?|라도)|(?<![가-힣])다\s*(?:괜찮|좋아|좋습|돼|됩니다)"
    r"|알아서\s*(?:해|하|골라|고르|정해|정하|잡아|예약)|(?:너|니|네|당신|그쪽)(?:가|이)?\s*(?:골라|고르|정해|정하|선택)"
    r"|(?:편한|편하신|좋을|좋으실)\s*대로|(?:마음|맘)\s*대로"
    r"|(?:가능한|되는|비어\s*있는|비는|남는|쓸\s*수\s*있는)\s*(?:걸로|거|것|곳|데|자원)"
    r"|\b(?:any(?!\s*(?:time|day|date|hour|when))|anything|anywhere|whatever|whichever|either(?:\s+one)?"
    r"|no\s+preference|don'?t\s+care|(?:doesn'?t|does\s+not)\s+matter|you\s+(?:choose|pick|decide)|up\s+to\s+you)\b")
# ... unless the rest of its sentence turns it down ("아무거나 다 싫어", "상관없지 않아요", "아무 데나 하면 안 돼"),
_ANY_DECLINED = _compile(
    r"싫|안\s*(?:돼|되|해|했|할|된|될|함|하)|않|말고|빼고|아니|하지\s*마|지\s*마(?:세요|요|라|십시오)?|마세요|말아"
    r"|\b(?:no|not|never)\b|\bdon'?t\b(?!\s*care)|\bdo\s+not\b(?!\s*care)")
# ... it is said about another slot ("인원은 상관없어"), its sentence asks back ("아무거나요?") or adds a wish the
# offered list cannot answer ("근데 프로젝터 있는 걸로").
_OTHER_SUBJECT = _compile(
    r"(?:시간|시각|날짜|요일|인원|사람|명수|몇\s*명|목적|용도|\btime\b|\bdate\b|\bpeople\b)\s*(?:은|는|이|가|도)?\s*$")
_ASKS_BACK = _compile(r"[?？]|(?:까요?|나요|니|냐)\s*[.!~]*\s*$")
_BUT = _compile(r"근데|그런데|는데|은데|지만|\bbut\b|\bthough\b")
_FEATURE = _compile(
    r"프로젝터|빔|화이트\s*보드|칠판|모니터|화상|티비|스크린|창문|콘센트|조용"
    r"|\b(?:tv|projector|whiteboard|monitor|screen|window|quiet)\b")
# Size is in the list (정원): "큰 방" / "제일 넓은 데" picks the largest offered, "작은 데로" the smallest.
_SIZE_NOUN = r"(?=\s|방|데|곳|거|걸|자원|룸|$)"
_LARGEST = _compile(rf"(?:제일|가장|젤|최대한)\s*(?:큰|넓은|많이)|(?<![가-힣])(?:큰|넓은){_SIZE_NOUN}"
                    r"|\b(?:biggest|largest|big|large|bigger|larger)\b")
_SMALLEST = _compile(rf"(?:제일|가장|젤)\s*(?:작은|좁은)|(?<![가-힣])(?:작은|좁은){_SIZE_NOUN}|\b(?:smallest|small|smaller)\b")
# "The first one" / "2번" / "마지막" / "option 3"; a whole answer that is one digit ("2", "2번이요").
_ORDINAL = _compile(
    r"(?<![0-9])(?P<num>[1-9])\s*번(?:\s*째)?(?!\s*(?:시|분|명))|(?P<word>첫|두|세|네|다섯|여섯)\s*(?:번\s*)?째"
    r"|(?P<first>처음|맨\s*(?:앞|위)|제일\s*(?:앞|위))|(?P<last>마지막|맨\s*(?:끝|뒤|아래))"
    r"|\b(?P<en>first|second|third|fourth|fifth|sixth|last)\b|(?:\boption|\bnumber|\bno\.?|#)\s*(?P<en_num>[1-9])\b")
_ORDINAL_WORDS = {"첫": 1, "두": 2, "세": 3, "네": 4, "다섯": 5, "여섯": 6, "first": 1, "second": 2, "third": 3,
                  "fourth": 4, "fifth": 5, "sixth": 6}
_BARE_ORDINAL = _compile(
    r"^\s*(?P<num>[1-9])\s*(?:번)?\s*(?:이요|이에요|으로|로)?\s*(?:할게요?|해\s*(?:줘|주세요|요)?|요)?\s*[.!~]*\s*$")
# A bare room number such as "202" (rooms are named "회의실 202"); not a head count, time or date.
_BARE_NUMBER = _compile(r"(?<![0-9A-Za-z-])(?P<n>[0-9]{3})(?![0-9])(?!\s*(?:명|분|시|일|월|원|년|호))")
# A resource mention the answer leaves out: "회의실 202 말고", "202호는 빼고", "201번 말고", "1번 방은 빼고",
# "첫 번째 거 말고", "둘 다 빼고", "스터디룸은 싫어", "301은 안 돼요", "2번 아니 3번", "except R-101" ("A 아니면 B" offers
# both: see _picks).
_EXCLUDE_AFTER = _compile(
    r"^\s*(?:번|호실?)?\s*(?:거|것|꺼|걸|방|자원|데|곳)?\s*(?:은|는|이|가|을|를|만|도)?\s*(?:(?:둘|셋|넷)\s*)?(?:다|모두|전부)?\s*"
    r"(?P<mark>말고|말구|빼고|빼구|빼면|빼|제외|아니면|아니고|아니구|아닌|아니(?:다|야|에요|예요)?(?![가-힣])|말곤|말아"
    r"|외에|외의|외|싫|별로|패스|안\s*(?:돼|되|됩|할|해|쓸|써))")
_EXCLUDE_BEFORE = _compile(r"(?:\bexcept(?:\s+for)?|\bnot|\bbut\s+not|\bother\s+than|\bbesides)\s*(?:the\s+)?$")
# Mentions listed together share the exclusion said once after (or before) the list: "세미나실 201, 대회의실 301 빼고",
# "1번이랑 3번은 말고", "101번, 102번 빼고", "1번 방이랑 2번 방 말고", "201도 301도 싫어", "except 201 and 301".
_LIST_GLUE = _compile(r"^\s*(?:번|호실?)?\s*(?:거|것|꺼|방|자원|데|곳)?\s*"
                      r"(?:,|、|/|&|\+|와|과|이랑|랑|하고|및|또는|이나|나|도|\band\b|\bor\b)?\s*,?\s*$")
# With an exclusion, "the others" is a choice too: "202 말고 다른 거", "회의실 202만 아니면 돼", "201 빼고 나머지".
_OTHERS_OK = _compile(r"다른\s*(?:거|것|곳|데|자원|방|걸로)|아니면\s*(?:돼|되|괜찮|좋|아무)|나머지"
                      r"|남은\s*(?:거|것|곳|데|자원|방|하나|걸로)|\bany\s*other\b|\banother\b"
                      r"|\bsomething\s+else\b|\bothers?\b|\bthe\s+rest\b")
_PLACE = _compile(r"데|곳|어디|장소|\banywhere\b")
_SIZES = ("largest", "smallest")
_ROOM_NOUN = re.compile(r"\s*(?:방|룸)")


@cache
def _resource_facts() -> dict[str, tuple[int, bool]]:
    """``resource_id -> (capacity, requires_training)`` of the seed world."""
    return {r.resource_id: (r.capacity, r.requires_training) for r in build_seed().resources}


def _sentence(folded: str, at: re.Match[str]) -> tuple[int, int]:
    """``[start, end)`` of the sentence that holds ``at`` (its closing ``?`` / ``.`` / ``!`` included)."""
    start = max((folded.rfind(mark, 0, at.start()) for mark in ".!?？。\n"), default=-1) + 1
    ends = [i for mark in ".!?？。\n" if (i := folded.find(mark, at.end())) >= 0]
    return start, (min(ends) + 1 if ends else len(folded))


def _asks_back(folded: str, at: re.Match[str]) -> bool:
    """True when the sentence of ``at`` is a question ("아무거나요?", "1번이요?")."""
    start, end = _sentence(folded, at)
    return bool(_ASKS_BACK.search(folded[start:end]))


def _any_consent(folded: str) -> re.Match[str] | None:
    """The first "any of them" phrase the answer means as consent, or None."""
    for match in _ANY_CHOICE.finditer(folded):
        if _OTHER_SUBJECT.search(folded[max(0, match.start() - 12):match.start()]) or _asks_back(folded, match):
            continue
        rest = folded[match.end():_sentence(folded, match)[1]]
        if _ANY_DECLINED.search(rest) or (_BUT.search(rest) and _FEATURE.search(rest)):
            continue
        return match
    return None


def _ordinal_index(match: re.Match[str], count: int) -> int:
    """The 0-based option an :data:`_ORDINAL` match names among ``count`` options (may be out of range)."""
    if match["first"]:
        return 0
    if match["last"] or (match["en"] or "").casefold() == "last":
        return count - 1
    word = match["num"] or match["en_num"]
    return (int(word) if word else _ORDINAL_WORDS[(match["word"] or match["en"]).casefold()]) - 1


def _picks(text: str, offered: Sequence[str]) -> list[tuple[_Mention, bool]]:
    """Resource mentions in an answer, in textual order, as ``(mention, left_out)``: catalog ids, names, keywords and
    aliases, kind words, a bare room number that names an offered room (or a room it leaves out), size words ("제일 작은
    거": source ``largest`` / ``smallest``; with the kind word after it, "큰 방": ``largest_kind`` / ``smallest_kind``
    and only that kind; resolved against the list by :func:`_resource_choice`) and positions in the offered list ("첫
    번째", "2번", "마지막"; source ``ordinal``, no candidate when out of range); none in a sentence that asks back. A
    kind word right after another mention is that mention's noun ("1번 방"), not a mention of its own.

    An exclusion leaves a mention out: 말고 / 빼고 / 아니 … after it (also after its 번 / 호 or a noun: "201번 말고",
    "첫 번째 거 빼고"), "except" / "not" before it -- and every mention listed with it ("세미나실 201, 대회의실 301
    빼고", "except 201 and 301"). "A 아니면 B" leaves nothing out: it offers both."""
    scan, catalog, folded = _Text(text), _catalog(), _fold(text)
    found = [_Mention(Span(*m.span()), term.candidates, term.source) for term in catalog.terms
             for m in scan.take(term.pattern)]
    for kind, rx in _KIND_PATTERNS.items():
        allowed = tuple(r for r in catalog.resource_ids if catalog.kinds[r] == kind)
        found.extend(_Mention(Span(*m.span()), allowed, "kind") for m in scan.take(rx))
    for m in scan.take(_BARE_NUMBER):
        ids = tuple(r for r in catalog.resource_ids if r.partition("-")[2] == m["n"])
        if ids:
            found.append(_Mention(Span(*m.span()), ids, "number"))
    for pattern, source in ((_LARGEST, "largest"), (_SMALLEST, "smallest")):
        for m in scan.take(pattern):
            if not _asks_back(folded, m):
                rooms = bool(_ROOM_NOUN.match(folded, m.end()))  # "큰방", "작은 방으로": no kind word of their own
                found.append(_Mention(Span(*m.span()), tuple(r for r in catalog.resource_ids
                                                              if not rooms or catalog.kinds[r] == "room"), source))
    for m in scan.take(_ORDINAL) if offered else ():
        if not _asks_back(folded, m):
            index = _ordinal_index(m, len(offered))
            found.append(_Mention(Span(*m.span()), (offered[index],) if 0 <= index < len(offered) else (), "ordinal"))
    merged: list[_Mention] = []
    for mention in sorted(found, key=lambda m: m.span):
        last = merged[-1] if merged else None
        if mention.source == "kind" and last is not None and not folded[last.span.end:mention.span.start].strip():
            if last.source in _SIZES:  # "큰 방": the largest room
                merged[-1] = _Mention(Span(last.span.start, mention.span.end),
                                      tuple(r for r in last.candidates if r in mention.candidates), f"{last.source}_kind")
            continue  # "1번 방": the noun of the mention before it
        merged.append(mention)
    found, count = merged, len(merged)

    def glued(i: int) -> bool:  # found[i] and found[i + 1] are items of one list
        return bool(_LIST_GLUE.match(folded[found[i].span.end:found[i + 1].span.start]))

    after: list[bool] = []
    for i, mention in enumerate(found):
        mark = _EXCLUDE_AFTER.match(folded[mention.span.end:mention.span.end + 16])
        either = mark is not None and mark["mark"] == "아니면" and i + 1 < count and not folded[
            mention.span.end + mark.end():found[i + 1].span.start].strip(" ,")  # "1번 아니면 2번": either one
        after.append(mark is not None and not either)
    before = [bool(_EXCLUDE_BEFORE.search(folded[max(0, m.span.start - 16):m.span.start])) for m in found]
    for i in range(count - 2, -1, -1):  # "A, B 빼고": the exclusion after B covers A
        after[i] = after[i] or (after[i + 1] and glued(i))
    for i in range(1, count):  # "except A and B": the exclusion before A covers B
        before[i] = before[i] or (before[i - 1] and glued(i - 1))
    out = []
    for mention, left_out in zip(found, (a or b for a, b in zip(after, before, strict=True)), strict=True):
        if mention.source == "number" and not left_out and not set(mention.candidates) & set(offered):
            continue  # a bare number names an offered room only
        out.append((mention, left_out))
    return out


def _size(mention: _Mention) -> str | None:
    """``largest`` / ``smallest`` for a size mention ("큰 방", "작은 거"), else None."""
    word = mention.source.split("_")[0]
    return word if word in _SIZES else None


def _sized(mention: _Mention, among: Iterable[str]) -> tuple[str, ...]:
    """The largest / smallest (by capacity) resource of ``among`` that a size mention allows, as candidates."""
    ids = [r for r in among if r in mention.candidates]
    if not ids:
        return ()
    pick = max if _size(mention) == "largest" else min
    return (pick(ids, key=lambda r: _resource_facts()[r][0]),)


def _default_pool(phrase: str) -> tuple[str, ...]:
    """What "any" means before any list was shown: every room for a place word (아무 데나, 어디든), else every
    resource -- rooms first, resources that need training last."""
    catalog = _catalog()
    rooms_only = bool(_PLACE.search(phrase))
    ids = [r for r in catalog.resource_ids if not rooms_only or catalog.kinds[r] == "room"]
    return tuple(sorted(ids, key=lambda r: (catalog.kinds[r] != "room", _resource_facts()[r][1])))


_Choice = tuple[Slot[tuple[str, ...]] | None, bool, tuple[str, ...]]


def _resource_choice(text: str, offered: tuple[str, ...], earlier: Sequence[str] = ()) -> _Choice:
    """What an answer to "which resource?" chooses -> ``(choice, none, excluded)``: the chosen candidates (None: the
    request grammar's reading of the answer stands -- never when the answer leaves something out); whether the answer
    clearly chose nothing (a refusal, a question, a wish the list cannot answer, exclusions that leave more than one
    option), so that reading must be dropped too; and the resources it leaves out, in the order it names them --
    never among the chosen. A size word picks by capacity: "큰 방 말고" leaves out the largest room offered, "작은 데로"
    chooses the smallest one left.

    ``earlier``: resources left out in earlier answers. "Any", a kind, a size or "the rest" never brings them back;
    naming one alone does (the user's explicit choice)."""
    folded = _fold(text)
    whole = _BARE_ORDINAL.match(folded)
    if offered and whole is not None:  # the whole answer is a position: "2", "3번이요"
        index = int(whole["num"]) - 1
        if not 0 <= index < len(offered):
            return None, True, ()
        return Slot((offered[index],), (Span(*whole.span("num")),), "ordinal"), False, ()
    catalog = _catalog().resource_ids
    picks = [(replace(m, candidates=_sized(m, offered or catalog)) if _size(m) and left_out else m, left_out)
             for m, left_out in _picks(text, offered)]  # "큰 방 말고": the largest of what was offered
    excluded = tuple(dict.fromkeys(r for mention, left_out in picks if left_out for r in mention.candidates))
    gone = {*excluded, *earlier}
    pool = tuple(r for r in offered if r not in gone)
    rest = tuple(r for r in catalog if r not in gone)
    named = [m for m, left_out in picks if not left_out and m.source not in ("kind", "ordinal") and not _size(m)]
    sizes = [m for m, left_out in picks if not left_out and _size(m)]
    kinds = [m for m, left_out in picks if not left_out and m.source == "kind"]
    places = [m for m, left_out in picks if not left_out and m.source == "ordinal"]
    if named:  # names win: what they name together (or, when they name different ones, each), minus what is left out
        current = named[0].candidates
        for mention in named[1:]:
            current = tuple(r for r in current if r in mention.candidates) or tuple(
                dict.fromkeys((*current, *mention.candidates)))  # "201이나 202": either
        chosen = tuple(r for r in current if r not in excluded)
        if len(chosen) > 1:  # a word that names several ("회의실") keeps out what earlier answers left out, if it can
            chosen = tuple(r for r in chosen if r not in earlier) or chosen
        if len(chosen) > 1 and sizes:  # "회의실 중에 큰 방": the largest of them
            chosen = _sized(sizes[0], chosen) or chosen
        return (Slot(chosen, tuple(m.span for m in named), "answer"), False, excluded) if chosen \
            else (None, True, excluded)
    for mention in (m for m in sizes if m.source.endswith("_kind")):  # "제일 큰 방": the largest room offered
        if picked := _sized(mention, pool) or _sized(mention, rest):
            return Slot(picked, (mention.span,), "answer"), False, excluded
    if kinds:  # "아무 방이나": the offered ones of that kind
        allowed = {r for r in kinds[0].candidates if all(r in m.candidates for m in kinds)}
        base = tuple(r for r in pool if r in allowed)
        spans = tuple(m.span for m in kinds)
        if sizes and (picked := _sized(sizes[0], base or tuple(r for r in rest if r in allowed))):
            return Slot(picked, spans, "answer"), False, excluded  # "아무 방이나 큰 거"
        if _FEATURE.search(folded):
            return None, True, excluded  # "프로젝터 있는 방": the offered list cannot tell
        if base:
            return Slot(base, spans, "answer"), False, excluded
        if not offered and gone:  # before any list: every resource of that kind but the ones left out
            kept = tuple(r for r in rest if r in allowed)
            return (Slot(kept, spans, "answer"), False, excluded) if kept else (None, True, excluded)
        return None, bool(excluded), excluded
    if places:  # "2번", "첫 번째 말고 두 번째", "1번 아니면 2번"
        chosen = tuple(dict.fromkeys(r for m in places for r in m.candidates if r not in excluded))
        if not chosen or any(not m.candidates for m in places):
            return None, True, excluded  # "5번" of three options, or a position the answer also leaves out
        return Slot(chosen, tuple(m.span for m in places), "ordinal"), False, excluded
    if sizes and (picked := _sized(sizes[0], pool)):  # "작은 데로": the smallest offered
        return Slot(picked, (Span(0, len(text)),), "answer"), False, excluded
    consent = _any_consent(folded)
    others = _OTHERS_OK.search(folded) if excluded else None
    if consent is not None or others is not None:
        match = consent or others
        assert match is not None
        base = pool if offered else tuple(r for r in _default_pool(match.group()) if r not in gone)
        return (Slot(base, (Span(*match.span()),), "any_listed"), False, excluded) if base else (None, True, excluded)
    if excluded and len(pool) == 1:  # "201 말고 301 말고" of three options: the one left
        return Slot(pool, tuple(m.span for m, left_out in picks if left_out), "answer"), False, excluded
    return None, bool(excluded), excluded


def _end_after(slots: Slots, start: object) -> Slots:
    """A bare end hour in an answer ("8시까지") read against the start the request already gave: the first option
    after it, as the request grammar reads an end in the same sentence (07:00 + "8시까지" -> 08:00, not 20:00)."""
    end = slots.end
    if not isinstance(start, str) or slots.start is not None or end is None or not any(
            f.code == "TIME_PERIOD_ASSUMED" and f.field == "end" for f in slots.flags):
        return slots
    value, begin = parse_hm(end.value), parse_hm(start)
    other = value + 12 * 60 if value < 12 * 60 else value - 12 * 60
    later = [option for option in sorted((value, other)) if option > begin]
    if not later or later[0] == value:
        return slots
    return replace(slots, end=Slot(_hm(later[0]), end.spans, "paired"),
                   flags=tuple(f for f in slots.flags if not (f.code == "TIME_PERIOD_ASSUMED" and f.field == "end")))


def parse_answer(text: str, now: datetime, *, needed: Sequence[str] = (), offered: Sequence[str] = (),
                 known: Mapping[str, Any] | None = None) -> Slots:
    """Parse the user's answer to a clarification question: :func:`parse_request` plus the readings an answer needs.

    ``needed`` are the slots the question asked for, ``offered`` the resource ids it listed (in its order, "1번"
    first), ``known`` the request's slots so far. A bare end hour is read against the known start. When the question
    asked for a resource, the answer may choose by name or number ("202", also among the offered), by position
    ("첫 번째", "2번"), by size ("제일 큰 방"), or mean "any of them" (아무거나, 상관없어, 아무 데나, 어디든, 편한 대로
    …): the offered resources become its candidates, with the phrase as their provenance span -- the user's
    explicit choice (C8), like 아무 방 choosing every room; before any list "any" means every room (place words) or
    every resource. "X 말고 / 빼고" leaves X out -- a name, a number, a position ("1번 말고 2번") and every item of a
    list before it ("세미나실 201, 대회의실 301 빼고") -- and never chooses it; exclusions that leave one option choose
    it, more than one choose nothing. Resources left out in earlier answers (``known["excluded_resources"]``) stay
    out unless named again. An "any" that the sentence turns down, asks back or narrows by a wish the list cannot
    answer chooses nothing, and the question is asked again. The kind is never changed, so the search already made
    serves the choice. Any other answer parses exactly as a request does: nothing is invented.
    """
    slots = _end_after(parse_request(text, now), (known or {}).get("start"))
    if "resource_id" not in needed:
        return slots
    choice, none, _ = _resource_choice(text, tuple(offered), tuple((known or {}).get("excluded_resources") or ()))
    if choice is None and not none:
        return slots
    flags = tuple(f for f in slots.flags if f.code != "RESOURCE_MISSING"
                  and not (f.code == "CONFLICTING_VALUES" and f.field in ("resource_id", "kind")))
    return replace(slots, resource=choice, kind=None, flags=flags)


def excluded_resources(text: str, offered: Sequence[str] = ()) -> tuple[str, ...]:
    """The resources an answer to "which resource?" leaves out, in the order it names them: "201 말고", "1번 빼고"
    (a position counts in ``offered``), "세미나실 201, 대회의실 301 빼고"; empty when it leaves none out. The agent
    keeps them, so a question asked again no longer offers them (see :func:`parse_answer`)."""
    return _resource_choice(text, tuple(offered))[2]
