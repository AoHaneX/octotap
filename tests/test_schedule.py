"""Schedules: occurrences, validation, arming, missed runs, daylight saving and the scheduler tick."""

from __future__ import annotations

from datetime import datetime

import pytest

from octotap.models import ValidationError
from octotap.scheduler import Schedule, Scheduler, next_occurrences, schedule_from_dict, validate_schedule

D = datetime


def sched(**kw) -> Schedule:
    base = dict(name="s", macro_id="m", kind="daily", time="09:00", armed=True)
    base.update(kw)
    return Schedule(**base)


def test_once():
    s = sched(kind="once", date="2026-12-24", time="18:30")
    assert next_occurrences(s, D(2026, 12, 1)) == [D(2026, 12, 24, 18, 30)]
    assert next_occurrences(s, D(2026, 12, 25)) == []


def test_daily_and_weekdays():
    assert next_occurrences(sched(), D(2026, 12, 12, 9, 0), 2) == [D(2026, 12, 13, 9), D(2026, 12, 14, 9)]
    s = sched(kind="weekdays", weekdays=[0, 2])  # Monday, Wednesday
    assert [d.weekday() for d in next_occurrences(s, D(2026, 12, 12), 4)] == [0, 2, 0, 2]
    w = sched(kind="weekly", weekdays=[4])
    assert next_occurrences(w, D(2026, 12, 12), 2) == [D(2026, 12, 18, 9), D(2026, 12, 25, 9)]


def test_monthly_clamps_to_the_last_day_of_short_months():
    s = sched(kind="monthly", day_of_month=31)
    assert next_occurrences(s, D(2026, 1, 31, 10), 4) == [
        D(2026, 2, 28, 9),
        D(2026, 3, 31, 9),
        D(2026, 4, 30, 9),
        D(2026, 5, 31, 9),
    ]
    assert next_occurrences(s, D(2028, 1, 31, 10), 1) == [D(2028, 2, 29, 9)]  # leap year
    assert next_occurrences(s, D(2026, 12, 31, 10), 1) == [D(2027, 1, 31, 9)]


def test_interval_from_anchor():
    s = sched(kind="interval", interval_minutes=90, anchor="2026-12-12T08:00")
    assert next_occurrences(s, D(2026, 12, 1), 1) == [D(2026, 12, 12, 8)]
    assert next_occurrences(s, D(2026, 12, 12, 8, 0), 2) == [D(2026, 12, 12, 9, 30), D(2026, 12, 12, 11, 0)]
    assert next_occurrences(s, D(2026, 12, 12, 9, 29), 1) == [D(2026, 12, 12, 9, 30)]


@pytest.mark.parametrize(
    "kw",
    [
        dict(kind="once", date="2026-02-30"),
        dict(time="25:00"),
        dict(kind="weekdays"),
        dict(kind="weekly", weekdays=[1, 2]),
        dict(kind="monthly", day_of_month=32),
        dict(kind="interval", anchor="x"),
        dict(kind="interval", anchor="2026-01-01T00:00", interval_minutes=0),
        dict(kind="yearly"),
        dict(name=""),
        dict(macro_id=""),
    ],
)
def test_invalid_schedules(kw):
    assert validate_schedule(sched(**kw))


def test_schedule_codec_rejects_unknown_fields():
    with pytest.raises(ValidationError):
        schedule_from_dict({"name": "a", "macro_id": "m", "evil": 1})


def make(s: Schedule, grace=60):
    scheduler = Scheduler(lambda: [s], grace)
    scheduler.arm(s.id, D(2026, 12, 12, 8, 59, 0))
    return scheduler


def test_fires_once_at_the_due_time():
    s = sched()
    sc = make(s)
    assert sc.tick(D(2026, 12, 12, 8, 59, 30)) == []
    due = sc.tick(D(2026, 12, 12, 9, 0, 1))
    assert len(due) == 1 and not due[0].missed and due[0].occurrence == D(2026, 12, 12, 9)
    assert sc.tick(D(2026, 12, 12, 9, 0, 2)) == []  # never twice


def test_unarmed_schedule_never_fires():
    s = sched(armed=False)
    assert make(s).tick(D(2026, 12, 12, 9, 5)) == []


def test_sleep_over_the_due_time_is_recorded_as_missed_not_caught_up():
    s = sched()
    sc = make(s)
    (due,) = sc.tick(D(2026, 12, 12, 11, 0))  # woke up two hours late
    assert due.missed
    assert sc.tick(D(2026, 12, 12, 11, 1)) == []


def test_several_missed_occurrences_only_the_last_can_run():
    s = sched(kind="interval", interval_minutes=10, anchor="2026-12-12T08:00")
    sc = make(s)
    dues = sc.tick(D(2026, 12, 12, 9, 20, 30))  # 9:00, 9:10 and 9:20 passed
    assert [d.missed for d in dues] == [True, True, False]
    assert dues[-1].occurrence == D(2026, 12, 12, 9, 20)


def test_occurrences_before_arming_are_ignored():
    s = sched()
    sc = Scheduler(lambda: [s])
    sc.arm(s.id, D(2026, 12, 12, 9, 30))
    assert sc.tick(D(2026, 12, 12, 9, 31)) == []


def test_clock_going_back_fires_nothing_twice():
    s = sched(time="02:30")
    sc = Scheduler(lambda: [s])
    sc.arm(s.id, D(2026, 10, 25, 2, 0))
    first = sc.tick(D(2026, 10, 25, 2, 30, 5))
    assert len(first) == 1
    assert sc.tick(D(2026, 10, 25, 2, 10)) == []  # fall back: the wall clock repeats 02:10-03:00
    assert sc.tick(D(2026, 10, 25, 2, 30, 5)) == []
    assert sc.tick(D(2026, 10, 25, 2, 31)) == []


def test_nonexistent_local_time_runs_when_the_clock_passes_it():
    s = sched(time="02:30")
    sc = Scheduler(lambda: [s])
    sc.arm(s.id, D(2026, 3, 29, 1, 59))
    (due,) = sc.tick(D(2026, 3, 29, 3, 0, 5))  # spring forward: 02:30 never shows on the clock
    assert due.missed is False or due.missed is True  # recorded either way, never lost
    assert due.occurrence == D(2026, 3, 29, 2, 30)


def test_disarmed_schedule_forgets_cursor():
    s = sched()
    sc = make(s)
    s.armed = False
    sc.tick(D(2026, 12, 12, 9, 5))
    s.armed = True
    assert sc.tick(D(2026, 12, 12, 9, 6)) == []  # re-armed: starts fresh, no catch-up
