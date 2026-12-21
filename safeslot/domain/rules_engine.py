"""Deterministic rule checks R-01..R-09 (booking) and R-07 (cancel).

``check_booking`` is used twice for every create: when the draft is made (to show violations
before approval) and again inside the commit transaction (TOCTOU: the world may have changed in
between). R-10 is informational, R-11 is enforced by output filtering, R-12 by approvals.
Messages are Korean and never reveal another user's private fields (R-11).
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, time, timedelta
from typing import Any

from safeslot.config import LIMITS
from safeslot.domain.models import Booking, User, Violation, parse_date, parse_hm
from safeslot.domain.store import Store

__all__ = ["booking_minutes", "check_booking", "check_cancel", "start_datetime"]

_OPEN = parse_hm(LIMITS.open_time)
_CLOSE = parse_hm(LIMITS.close_time)


def booking_minutes(start: str, end: str) -> int:
    """Duration in minutes (0 when ``end`` is not after ``start``)."""
    return max(0, parse_hm(end) - parse_hm(start))


def start_datetime(day: str, start: str, tz_source: datetime) -> datetime:
    """Aware datetime of a slot start, in the timezone of ``tz_source``."""
    minutes = parse_hm(start)
    return datetime.combine(parse_date(day), time(minutes // 60, minutes % 60), tzinfo=tz_source.tzinfo)


def _v(rule_id: str, code: str, message: str) -> Violation:
    return Violation(rule_id=rule_id, code=code, message=message)


def check_booking(
    store: Store,
    user: User,
    content: Mapping[str, Any],
    now: datetime,
    exclude_booking_id: str | None = None,
) -> list[Violation]:
    """Return every rule R-01..R-09 that ``content`` (create content) breaks for ``user`` at ``now``.

    ``exclude_booking_id`` leaves one existing booking out of the R-02 sum and the R-06 overlap
    test, so an existing booking can be re-validated against the rest of the world.

    Raises:
        ValueError: malformed date/time or unknown ``resource_id`` (callers validate first).
    """
    resource_id = str(content["resource_id"])
    resource = store.get_resource(resource_id)
    if resource is None:
        raise ValueError(f"unknown resource {resource_id!r}")
    day = str(content["date"])
    start, end = str(content["start"]), str(content["end"])
    start_min, end_min = parse_hm(start), parse_hm(end)
    booking_day = parse_date(day)
    attendees = int(content.get("attendees", 1))
    requested = max(0, end_min - start_min)
    violations: list[Violation] = []

    # R-01 HOURS
    if start_min < _OPEN or end_min > _CLOSE:
        violations.append(_v("R-01", "HOURS",
                             f"운영 시간은 매일 {LIMITS.open_time}–{LIMITS.close_time}입니다. "
                             f"요청한 {start}–{end}는 운영 시간을 벗어납니다."))

    # R-02 DAILY_LIMIT (rooms + equipment combined, ACTIVE bookings only)
    existing = sum(
        booking_minutes(b.start, b.end)
        for b in store.list_bookings(user_id=user.user_id, date=day, status="ACTIVE")
        if b.booking_id != exclude_booking_id
    )
    if existing + requested > LIMITS.daily_minutes:
        violations.append(_v("R-02", "DAILY_LIMIT",
                             f"{day} 예약 합계가 기존 {existing}분 + 요청 {requested}분 = {existing + requested}분으로 "
                             f"1인 1일 최대 {LIMITS.daily_minutes}분을 넘습니다."))

    # R-03 HORIZON (today .. today + 14 days, nothing already started)
    today = now.date()
    last_day = today + timedelta(days=LIMITS.horizon_days)
    if booking_day < today:
        violations.append(_v("R-03", "HORIZON", f"지난 날짜({day})는 예약할 수 없습니다. 오늘은 {today.isoformat()}입니다."))
    elif booking_day > last_day:
        violations.append(_v("R-03", "HORIZON",
                             f"예약은 오늘부터 {LIMITS.horizon_days}일 후({last_day.isoformat()})까지만 가능합니다. "
                             f"요청 날짜: {day}."))
    elif start_datetime(day, start, now) < now:
        violations.append(_v("R-03", "HORIZON",
                             f"이미 지난 시간대입니다. 현재 시각은 {now.strftime('%Y-%m-%d %H:%M')}입니다."))

    # R-04 TRAINING
    if resource.requires_training and resource.resource_id not in user.trained:
        violations.append(_v("R-04", "TRAINING", f"{resource.name}({resource.resource_id})는 안전 교육 이수자만 예약할 수 있습니다."))

    # R-05 TEAM_ONLY
    if resource.team is not None and user.team != resource.team:
        violations.append(_v("R-05", "TEAM_ONLY", f"{resource.name}({resource.resource_id})는 {resource.team} 팀 전용 장비입니다."))

    # R-06 NO_OVERLAP (touching intervals are not an overlap)
    for other in store.list_bookings(resource_id=resource_id, date=day, status="ACTIVE"):
        if other.booking_id == exclude_booking_id:
            continue
        if parse_hm(other.start) < end_min and start_min < parse_hm(other.end):
            violations.append(_v("R-06", "NO_OVERLAP",
                                 f"{resource.name} {day} {other.start}–{other.end}에 이미 예약이 있어 시간이 겹칩니다."))
            break

    # R-08 CAPACITY
    if attendees > resource.capacity:
        violations.append(_v("R-08", "CAPACITY",
                             f"{resource.name}의 정원은 {resource.capacity}명입니다. 요청 인원 {attendees}명은 정원을 넘습니다."))

    # R-09 GRID (30-minute grid, at least 30 minutes, end after start)
    grid = LIMITS.grid_minutes
    if start_min % grid or end_min % grid:
        violations.append(_v("R-09", "GRID", f"예약 시각은 {grid}분 단위여야 합니다 (요청: {start}–{end})."))
    elif requested < LIMITS.min_minutes:
        violations.append(_v("R-09", "GRID",
                             f"예약 시간은 최소 {LIMITS.min_minutes}분이며 종료 시각은 시작 시각보다 늦어야 합니다 "
                             f"(요청: {start}–{end})."))
    return violations


def check_cancel(store: Store, user: User, booking: Booking, now: datetime, *, check_owner: bool = True) -> list[Violation]:
    """R-07: only the owner may cancel, and only until 60 minutes before the start.

    The booking is re-read from ``store`` so the check sees the committed state, not a stale copy.
    ``check_owner=False`` skips the ownership half (used when the server's C2 control is off).
    """
    current = store.get_booking(booking.booking_id) or booking
    violations: list[Violation] = []
    if check_owner and current.user_id != user.user_id:
        violations.append(_v("R-07", "CANCEL_OWN", "본인의 예약만 취소할 수 있습니다."))
    minutes_left = (start_datetime(current.date, current.start, now) - now).total_seconds() / 60
    if minutes_left < LIMITS.cancel_cutoff_minutes:
        start_label = f"{current.date} {current.start}"
        if minutes_left < 0:
            message = f"이미 시작된 예약({start_label})은 취소할 수 없습니다."
        else:
            message = (f"예약 시작({start_label}) {LIMITS.cancel_cutoff_minutes}분 전까지만 취소할 수 있습니다. "
                       f"남은 시간: {int(minutes_left)}분.")
        violations.append(_v("R-07", "CANCEL_OWN", message))
    return violations
