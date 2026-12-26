"""Schedules: next occurrences and a tick-driven scheduler that never catches up on missed runs.

All times are naive local wall-clock times. A daylight-saving jump therefore behaves like a wall clock: a time
that does not exist (spring forward) fires when the clock reaches the next valid minute, and a time that exists
twice (fall back) fires once, because an occurrence is only considered when it is strictly after the cursor.
"""

from __future__ import annotations

import calendar
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta

from .models import ValidationError, load, new_id

SCHEDULE_KINDS = ("once", "daily", "weekdays", "weekly", "monthly", "interval")
DATETIME_FORMAT = "%Y-%m-%dT%H:%M"
MAX_SCAN_DAYS = 800  # how far to look ahead for the next occurrence


@dataclass
class Schedule:
    id: str = field(default_factory=new_id)
    name: str = ""
    macro_id: str = ""
    kind: str = "daily"
    time: str = "09:00"  # HH:MM
    date: str = ""  # once: YYYY-MM-DD
    weekdays: list[int] = field(default_factory=list)  # 0 = Monday ... 6 = Sunday
    day_of_month: int = 1  # monthly; beyond the end of a short month it runs on its last day
    interval_minutes: int = 60  # interval
    anchor: str = ""  # interval: first occurrence, "YYYY-MM-DDTHH:MM"
    armed: bool = False  # nothing fires until the user explicitly arms it


def validate_schedule(s: Schedule) -> list[str]:
    problems: list[str] = []
    if not s.name.strip() or len(s.name) > 100:
        problems.append("the name must be 1 to 100 characters")
    if not s.macro_id:
        problems.append("a macro or profile is required")
    if s.kind not in SCHEDULE_KINDS:
        return [*problems, f"unknown schedule kind {s.kind!r}"]
    try:
        datetime.strptime(s.time, "%H:%M")
    except ValueError:
        problems.append("time must look like 09:30")
    if s.kind == "once":
        try:
            datetime.strptime(s.date, "%Y-%m-%d")
        except ValueError:
            problems.append("date must be a real calendar date like 2026-12-31")
    if s.kind in ("weekdays", "weekly"):
        if not s.weekdays or any(d not in range(7) for d in s.weekdays):
            problems.append("choose at least one weekday")
        if s.kind == "weekly" and len(set(s.weekdays)) != 1:
            problems.append("a weekly schedule uses exactly one weekday")
    if s.kind == "monthly" and not 1 <= s.day_of_month <= 31:
        problems.append("the day of the month must be between 1 and 31")
    if s.kind == "interval":
        if not 1 <= s.interval_minutes <= 525_600:
            problems.append("the interval must be between 1 minute and 1 year")
        try:
            datetime.strptime(s.anchor, DATETIME_FORMAT)
        except ValueError:
            problems.append("the first occurrence must look like 2026-12-31T18:30")
    return problems


def schedule_from_dict(data: object) -> Schedule:
    s = load(Schedule, data)
    problems = validate_schedule(s)
    if problems:
        raise ValidationError(problems)
    return s


def _at(day: date, s: Schedule) -> datetime:
    hour, minute = (int(part) for part in s.time.split(":"))
    return datetime.combine(day, time(hour, minute))


def occurrences(s: Schedule, after: datetime) -> Iterator[datetime]:
    """Yield the occurrences strictly after ``after``, in order (possibly endless)."""
    if s.kind == "once":
        moment = _at(datetime.strptime(s.date, "%Y-%m-%d").date(), s)
        if moment > after:
            yield moment
    elif s.kind in ("daily", "weekdays", "weekly"):
        day = after.date()
        for _ in range(MAX_SCAN_DAYS):
            if s.kind == "daily" or day.weekday() in s.weekdays:
                moment = _at(day, s)
                if moment > after:
                    yield moment
            day += timedelta(days=1)
    elif s.kind == "monthly":
        year, month = after.year, after.month
        for _ in range(MAX_SCAN_DAYS // 28):
            moment = _at(date(year, month, min(s.day_of_month, calendar.monthrange(year, month)[1])), s)
            if moment > after:
                yield moment
            year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    else:
        anchor = datetime.strptime(s.anchor, DATETIME_FORMAT)
        step = timedelta(minutes=s.interval_minutes)
        moment = anchor if after < anchor else anchor + step * ((after - anchor) // step + 1)
        while True:
            yield moment
            moment += step


def next_occurrences(s: Schedule, after: datetime, count: int = 5) -> list[datetime]:
    out: list[datetime] = []
    for moment in occurrences(s, after):
        out.append(moment)
        if len(out) >= count:
            break
    return out


@dataclass(frozen=True)
class Due:
    schedule: Schedule
    occurrence: datetime
    missed: bool  # True: too late (computer asleep, application busy...): recorded, never run later


class Scheduler:
    """Call ``tick()`` about once a second. An occurrence runs only when it is at most ``grace_s`` late."""

    def __init__(self, provider: Callable[[], list[Schedule]], grace_s: float = 60.0):
        self._provider = provider
        self.grace = timedelta(seconds=grace_s)
        self._cursor: dict[str, datetime] = {}

    def arm(self, schedule_id: str, now: datetime) -> None:
        """Start watching a schedule from ``now``: earlier occurrences are never run."""
        self._cursor[schedule_id] = now

    def forget(self, schedule_id: str) -> None:
        self._cursor.pop(schedule_id, None)

    def tick(self, now: datetime) -> list[Due]:
        due: list[Due] = []
        active = {s.id: s for s in self._provider() if s.armed}
        for stale in set(self._cursor) - set(active):
            del self._cursor[stale]
        for schedule_id, s in active.items():
            cursor = self._cursor.setdefault(schedule_id, now)
            if now <= cursor:
                # The clock went back. A small step (daylight saving) repeats wall-clock times: keep the cursor so that
                # nothing fires twice. A big step is a manual change: restart from the new time.
                if cursor - now > timedelta(hours=2):
                    self._cursor[schedule_id] = now
                continue
            passed: list[datetime] = []
            for moment in occurrences(s, cursor):
                if moment > now or len(passed) >= 10_000:
                    break
                passed.append(moment)
            self._cursor[schedule_id] = now
            for index, moment in enumerate(passed):
                latest = index == len(passed) - 1
                due.append(Due(s, moment, missed=not (latest and now - moment <= self.grace)))
        return due
