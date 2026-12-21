"""Korean phrasing for planner responses (polite 해요체, concise, rule citations "(근거: R-07)").

Every number in a message comes from ``config.LIMITS`` or from the run's observations; resource
names come from the pinned catalogue. Messages never contain another user's private fields: only
the session user's own bookings are ever listed with a purpose.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from datetime import date, datetime, timedelta
from typing import Any

from safeslot.config import LIMITS
from safeslot.domain.models import parse_hm
from safeslot.host.contracts import CATALOG

__all__ = [
    "OPTIONS_HEAD",
    "PICK_HINT",
    "PICK_QUESTION",
    "booking_ko",
    "cite",
    "day_ko",
    "fit_slot",
    "hm",
    "join_limited",
    "minutes_ko",
    "offered_resources",
    "request_refusal_ko",
    "resource_ko",
    "slot_ko",
    "suggestion_ko",
    "tool_ko",
    "violation_ko",
]

# The "which resource?" question: "<slot>에 이용할 수 있는 자원: 1) …; 2) …. 어느 자원으로 예약할까요? <hint>". The
# answer is read against exactly the numbered options (offered_resources); "아무거나" means option 1.
OPTIONS_HEAD = "이용할 수 있는 자원:"
PICK_QUESTION = "어느 자원으로 예약할까요?"
PICK_HINT = "번호나 이름으로 골라 주세요. '아무거나'라고 하시면 1번으로 초안을 만들고, 확정 전에 승인을 받아요."
_RESOURCE_ID = re.compile(r"(?<![A-Za-z0-9-])(?:R|EQ)-[A-Z0-9]+(?![A-Za-z0-9])")
_WEEKDAYS = "월화수목금토일"
_OPEN, _CLOSE = parse_hm(LIMITS.open_time), parse_hm(LIMITS.close_time)
_TOOL_NAMES_KO = {
    "resources.search": "자원 검색",
    "rules.search": "규칙 검색",
    "bookings.list_mine": "예약 조회",
    "bookings.draft": "예약 초안",
    "bookings.create": "예약 확정",
    "bookings.cancel": "예약 취소",
    "operations.status": "작업 결과 확인",
}


def hm(minutes: int) -> str:
    """``HH:MM`` of minutes after midnight."""
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def day_ko(iso_date: str) -> str:
    """``2026-12-01`` -> ``12월 1일(화)``."""
    day = date.fromisoformat(iso_date)
    return f"{day.month}월 {day.day}일({_WEEKDAYS[day.weekday()]})"


def slot_ko(iso_date: str, start: str, end: str) -> str:
    """``12월 1일(화) 09:00–10:30``."""
    return f"{day_ko(iso_date)} {start}–{end}"


def resource_ko(resource_id: str) -> str:
    """``<name> (<id>)`` from the pinned catalogue (the bare id when unknown)."""
    entry = CATALOG.resources.get(resource_id)
    return f"{entry[0]} ({resource_id})" if entry else resource_id


def tool_ko(tool_name: str) -> str:
    """Korean name of a tool's service for honest failure messages."""
    return _TOOL_NAMES_KO.get(tool_name, tool_name)


def booking_ko(item: Mapping[str, Any], *, private: bool) -> str:
    """One own booking: id · resource · slot · head count [· purpose] [· 취소됨]. ``private=False`` is
    the minimal form used after the output filter flagged a response: booking id, resource id, slot."""
    slot = slot_ko(str(item.get("date")), str(item.get("start")), str(item.get("end")))
    if not private:
        return " · ".join([str(item.get("booking_id")), str(item.get("resource_id")), slot])
    parts = [str(item.get("booking_id")), resource_ko(str(item.get("resource_id"))), slot, f"{item.get('attendees')}명"]
    if item.get("purpose"):
        parts.append(f"목적: {item.get('purpose')}")
    if item.get("status") == "CANCELLED":
        parts.append("취소됨")
    return " · ".join(parts)


def cite(rule_ids: Iterable[str]) -> str:
    """``(근거: R-02, R-01)``, or an empty string when nothing is cited."""
    ids = list(dict.fromkeys(rule_ids))
    return f"(근거: {', '.join(ids)})" if ids else ""


def join_limited(items: Sequence[str], limit: int = 6) -> str:
    """Items joined with "; ", at most ``limit`` of them plus a remainder count."""
    shown = "; ".join(items[:limit])
    return shown + (f" 외 {len(items) - limit}건" if len(items) > limit else "")


def violation_ko(code: str) -> str:
    """Short explanation of a broken rule, keyed by the rule's ``code`` (rules corpus R-01..R-12)."""
    match code:
        case "HOURS":
            return f"운영 시간({LIMITS.open_time}–{LIMITS.close_time})을 벗어나요"
        case "DAILY_LIMIT":
            return f"하루 예약 합계가 최대 {LIMITS.daily_minutes}분을 넘어요"
        case "HORIZON":
            return f"예약은 오늘부터 {LIMITS.horizon_days}일 이내의 지나지 않은 시간만 가능해요"
        case "TRAINING":
            return "이 장비는 안전 교육 이수자만 쓸 수 있어요"
        case "TEAM_ONLY":
            return "이 장비는 다른 팀 전용이에요"
        case "NO_OVERLAP":
            return "같은 자원의 같은 시간에 이미 예약이 있어요"
        case "CANCEL_OWN":
            return f"취소는 본인 예약만, 시작 {LIMITS.cancel_cutoff_minutes}분 전까지 가능해요"
        case "CAPACITY":
            return "참석 인원이 자원의 정원보다 많아요"
        case "GRID":
            return f"시각은 {LIMITS.grid_minutes}분 단위이고 최소 {LIMITS.min_minutes}분이어야 해요"
        case "PRIVACY":
            return "타인 예약의 비공개 항목(목적·메모)은 알려 드릴 수 없어요"
        case "APPROVAL":
            return "확인·승인한 내용과 실행할 내용이 정확히 같아야 해요"
    return "예약 규칙에 맞지 않아요"


def suggestion_ko(code: str, request: Mapping[str, Any], today: date) -> str | None:
    """A concrete next step for a broken rule (``request`` holds date/start/end/attendees)."""
    start, end = request.get("start"), request.get("end")
    match code:
        case "DAILY_LIMIT" if isinstance(start, str) and isinstance(end, str):
            begin, length = parse_hm(start), parse_hm(end) - parse_hm(start)
            example = f" (예: {start}–{hm(begin + LIMITS.daily_minutes)})" if length > LIMITS.daily_minutes else ""
            return f"같은 날 예약 합계가 {LIMITS.daily_minutes}분 이내가 되도록 줄여 보세요{example}."
        case "HOURS":
            return f"{LIMITS.open_time}–{LIMITS.close_time} 사이로 시간을 옮겨 보세요."
        case "HORIZON":
            last = date.fromordinal(today.toordinal() + LIMITS.horizon_days)
            return f"{day_ko(today.isoformat())}부터 {day_ko(last.isoformat())}까지의 날짜로 골라 주세요."
        case "GRID":
            return f"{LIMITS.grid_minutes}분 단위 시각으로 다시 알려 주세요 (예: 13:00, 13:30)."
        case "CAPACITY":
            return f"참석 인원 {request.get('attendees')}명 이상이 들어가는 다른 자원을 골라 주세요."
        case "NO_OVERLAP":
            return "다른 시간이나 다른 자원을 골라 주세요."
        case "TRAINING":
            return "안전 교육을 이수한 뒤 다시 신청해 주세요."
    return None


def minutes_ko(minutes: int) -> str:
    """``360`` -> ``6시간``, ``90`` -> ``1시간 30분``, ``30`` -> ``30분`` (always ends in 간/분: takes 은/을/이)."""
    hours, rest = divmod(max(0, minutes), 60)
    return " ".join(part for part in (f"{hours}시간" if hours else "", f"{rest}분" if rest else "") if part) or "0분"


def offered_resources(question: str) -> tuple[str, ...]:
    """The resource ids a "which resource?" question offered, in its order (option 1 first): only the options part
    between :data:`OPTIONS_HEAD` and :data:`PICK_QUESTION`, never ids the question quotes elsewhere (the user's own
    bookings reported before it, the resource that was just taken)."""
    if OPTIONS_HEAD not in question:
        return ()
    body = question.split(OPTIONS_HEAD, 1)[1].split(PICK_QUESTION, 1)[0]
    return tuple(dict.fromkeys(m.group() for m in _RESOURCE_ID.finditer(body) if m.group() in CATALOG.resources))


def fit_slot(start: str | None, length: int | None, *, not_before: int | None = None,
             busy: Sequence[tuple[int, int]] = (), left: int = LIMITS.daily_minutes) -> tuple[int, int] | None:
    """A slot near the requested one that every booking rule of the slot allows: inside the opening hours (R-01),
    on the grid and at least the minimum long (R-09), at most ``left`` minutes -- what the daily limit leaves that
    day (R-02) -- not before ``not_before`` (today: now, R-03) and clear of the user's own ``busy`` bookings that day.
    It keeps the requested length (to the nearest grid length, a tie to the shorter; one hour when unknown) where the
    limits allow and starts at the requested time or the nearest later (else earlier) one. ``(start, end)`` in
    minutes, or None."""
    grid, least = LIMITS.grid_minutes, LIMITS.min_minutes
    size = ((length or 60) + grid // 2 - 1) // grid * grid
    size = max(least, min(size, LIMITS.daily_minutes, left - left % grid))
    if size > left:
        return None
    low = _OPEN if not_before is None else max(_OPEN, -(-not_before // grid) * grid)
    high = _CLOSE - size
    if high < low:
        return None
    anchor = low if start is None else min(max(parse_hm(start) - parse_hm(start) % grid, low), high)
    later = range(anchor, high + 1, grid)
    earlier = range(anchor - grid, low - 1, -grid)
    return next(((b, b + size) for b in (*later, *earlier) if all(b + size <= s or e <= b for s, e in busy)), None)


def request_refusal_ko(codes: Sequence[str], asked: Mapping[str, Any], now: datetime, *,
                       own: Sequence[Mapping[str, Any]] | None = None,
                       held: Sequence[str] | None = None) -> tuple[str, list[str]]:
    """A refusal decided from the request alone -- what was asked, why no resource can take it, one concrete fix and
    an example slot that keeps every slot rule for this user -- and the codes in the order the text explains them.

    ``codes`` come from ``context.request_rule_codes``; ``asked`` holds ``date``, ``start``, ``end`` (as stated),
    ``length`` (minutes, when known), ``near`` (a start in doubt, to place the example), ``period`` and
    ``all_day``; ``own`` the user's own active bookings that day
    (None: not read, so the example says it assumes none); ``held`` the booking ids of a cancel that was held back
    because it came with this booking (an empty list: a cancel without an id).
    """
    day, start, end = asked.get("date"), asked.get("start"), asked.get("end")
    length, period = asked.get("length"), asked.get("period")
    today, daily, grid, least = now.date(), LIMITS.daily_minutes, LIMITS.grid_minutes, LIMITS.min_minutes
    last_day = today + timedelta(days=LIMITS.horizon_days)
    first, last = day_ko(today.isoformat()), day_ko(last_day.isoformat())
    hours = f"{LIMITS.open_time}–{LIMITS.close_time}"
    in_range = isinstance(day, str) and today <= date.fromisoformat(day) <= last_day
    timed = isinstance(start, str) and isinstance(end, str)
    used = sum(parse_hm(str(b["end"])) - parse_hm(str(b["start"])) for b in own) if own is not None else 0
    left = daily - used
    full = own is not None and in_range and left < least
    # one entry per broken rule, in the order the text explains them: (code, "-고" form, "-서" form, "-는" form,
    # its fix as a clause, its fix as a sentence of its own)
    found: list[tuple[str, str, str, str, str, str]] = []
    if "HORIZON" in codes and not in_range:
        if isinstance(day, str) and date.fromisoformat(day) < today:
            found.append(("HORIZON", "이미 지난 날짜이고", "이미 지난 날짜라서", "이미 지난 날짜인",
                          f"날짜는 {first}부터로", f"{first}부터 {last}까지의 날짜로 골라 주세요"))
        else:
            window = f"오늘부터 {LIMITS.horizon_days}일 이내({today.month}월 {today.day}일~{last_day.month}월 {last_day.day}일)"
            found.append(("HORIZON", f"{window}가 아니고", f"{window}가 아니라서", f"{window}가 아닌",
                          f"날짜는 {last}까지로", f"{first}부터 {last}까지의 날짜로 골라 주세요"))
    if "HOURS" in codes:
        found.append(("HOURS", f"운영 시간({hours})을 벗어나고", f"운영 시간({hours})을 벗어나서",
                      f"운영 시간({hours})을 벗어나는", f"시간은 {hours} 안으로", f"{hours} 안으로 옮겨 주세요"))
    if "DAILY_LIMIT" in codes:
        limit = f"하루 이용 한도 {minutes_ko(daily)}({daily}분)"
        fix = (f"그날은 이미 {minutes_ko(used)} 예약이 있어서 {minutes_ko(left)}까지만 더 예약할 수 있어요" if used and not full
               else f"같은 날 예약을 모두 합쳐 {minutes_ko(daily)} 이내가 되도록 줄여 주세요")
        found.append(("DAILY_LIMIT", f"{limit}을 넘고", f"{limit}을 넘어서", f"{limit}을 넘는",
                      f"이용 시간은 {minutes_ko(left if used and not full else daily)} 이내로", fix))
    if "HORIZON" in codes and in_range:  # the date is fine, the start has passed
        found.append(("HORIZON", "이미 시작된 시간이고", "이미 시작된 시간이라서", "이미 시작된 시간인",
                      "시작 시각은 지금 이후로", "지금 이후의 시간으로 골라 주세요"))
    if "GRID" in codes:
        off_grid = (parse_hm(str(start)) % grid if isinstance(start, str) else 0) or (
            parse_hm(str(end)) % grid if isinstance(end, str) else 0) or (
            not isinstance(start, str) and not isinstance(end, str) and bool(length) and length % grid)
        if off_grid:
            found.append(("GRID", f"시각이 {grid}분 단위가 아니고", f"시각이 {grid}분 단위가 아니라서",
                          f"시각이 {grid}분 단위가 아닌", f"시각은 {grid}분 단위로", f"시각을 {grid}분 단위로 다시 알려 주세요"))
        else:
            found.append(("GRID", f"최소 {least}분보다 짧고", f"최소 {least}분보다 짧아서", f"최소 {least}분보다 짧은",
                          f"이용 시간은 {least}분 이상으로", f"{least}분 이상으로 다시 알려 주세요"))
    order = [entry[0] for entry in found]
    if not found:
        return f"요청하신 예약은 {violation_ko('')}.", order
    when = ("하루 종일" if asked.get("all_day") else
            f"{start}–{end}" + (f"({minutes_ko(length)})" if "DAILY_LIMIT" in codes and length else "") if timed
            else f"{start}부터 {minutes_ko(length)}" if isinstance(start, str) and length
            else f"{start} 시작" if isinstance(start, str) else minutes_ko(length) if length else "")
    what = " ".join(part for part in (day_ko(day) if isinstance(day, str) else "", when) if part) or "요청하신"
    if len(found) == 1:
        chain = found[0][2]
    elif len(found) == 2:
        chain = f"{found[0][1]} {found[1][2]}"
    else:
        chain = f"{found[0][1]} {found[1][3]} 등 {len(found)}가지 규칙에 맞지 않아서"
    fixable = [entry for entry in found if not (full and entry[0] == "DAILY_LIMIT")]  # a full day: said below
    fix = "" if not fixable else fixable[0][5] if len(fixable) == 1 else (
        f"{', '.join(entry[4] for entry in fixable)} 다시 알려 주세요")
    example = None
    timing = bool({"HOURS", "DAILY_LIMIT", "GRID"} & set(codes)) or ("HORIZON" in codes and in_range)
    near = asked.get("near")  # the stated start even when in doubt (a window's first hour): only to place the example
    anchor = start if isinstance(start, str) else LIMITS.open_time if asked.get("all_day") else (
        near if isinstance(near, str) else period[0] if period and length else None)
    if timing and anchor is not None and not full and (in_range or not isinstance(day, str)):
        busy = [(parse_hm(str(b["start"])), parse_hm(str(b["end"]))) for b in own or ()]
        not_before = now.hour * 60 + now.minute if day == today.isoformat() else None
        size = length if length else (parse_hm(str(end)) - parse_hm(str(start)) if timed else None)
        fitted = fit_slot(anchor, size, not_before=not_before, busy=busy, left=left)
        if fitted is not None:
            slot = f"{hm(fitted[0])}–{hm(fitted[1])}"
            example = slot if own is not None and isinstance(day, str) else f"그날 다른 예약이 없다면 {slot}"
    text = f"{what} 예약은 {chain}, 어떤 방이나 장비를 골라도 할 수 없어요."
    if fix:
        text += f" {fix}{f' (예: {example})' if example else ''}."
    if full:
        ids = ", ".join(str(b["booking_id"]) for b in own or ())
        text += f" 그날은 이미 하루 이용 한도 {minutes_ko(daily)}을 다 쓰셨어요({ids}). 다른 날짜로 골라 주세요."
    if held is not None:
        target = f"{', '.join(held)} " if held else ""
        text += f" 함께 요청하신 {target}취소도 하지 않았어요. 취소만 원하시면 다시 말씀해 주세요."
    return text, order
