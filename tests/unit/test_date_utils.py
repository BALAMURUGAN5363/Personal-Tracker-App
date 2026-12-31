from __future__ import annotations

import calendar
from datetime import date, time
from decimal import Decimal

import pytest

from app.core.date_utils import (
    DatePreset,
    DateRange,
    add_months,
    duration_hours,
    duration_minutes,
    elapsed_days,
    month_range,
    resolve_preset,
)
from app.core.exceptions import DateRangeError

WEDNESDAY = date(2026, 3, 18)


@pytest.mark.parametrize(
    ("preset", "start", "end"),
    [
        ("Today", date(2026, 3, 18), date(2026, 3, 18)),
        ("Yesterday", date(2026, 3, 17), date(2026, 3, 17)),
        ("This Week", date(2026, 3, 16), date(2026, 3, 22)),
        ("Last Week", date(2026, 3, 9), date(2026, 3, 15)),
        ("This Month", date(2026, 3, 1), date(2026, 3, 31)),
        ("Previous Month", date(2026, 2, 1), date(2026, 2, 28)),
        ("Last 3 Months", date(2026, 1, 1), date(2026, 3, 31)),
        ("Last 6 Months", date(2025, 10, 1), date(2026, 3, 31)),
        ("This Year", date(2026, 1, 1), date(2026, 12, 31)),
    ],
)
def test_presets(preset: str, start: date, end: date) -> None:
    assert resolve_preset(preset, today=WEDNESDAY) == DateRange(start, end)


def test_every_preset_resolves() -> None:
    for preset in DatePreset:
        resolve_preset(preset, today=WEDNESDAY, custom_start=WEDNESDAY, custom_end=WEDNESDAY)


def test_presets_across_a_year_boundary() -> None:
    new_year = date(2026, 1, 1)
    assert resolve_preset("Yesterday", today=new_year).start == date(2025, 12, 31)
    assert resolve_preset("Previous Month", today=new_year) == month_range(date(2025, 12, 5))
    assert resolve_preset("This Week", today=new_year).start == date(2025, 12, 29)


def test_previous_month_from_a_day_that_month_lacks() -> None:
    assert resolve_preset("Previous Month", today=date(2028, 3, 31)) == DateRange(
        date(2028, 2, 1), date(2028, 2, 29)
    )


def test_week_can_start_on_sunday() -> None:
    sunday = date(2026, 3, 15)
    week = resolve_preset("This Week", today=sunday, week_start=calendar.SUNDAY)
    assert week == DateRange(sunday, date(2026, 3, 21))


def test_custom_range() -> None:
    start, end = date(2026, 1, 5), date(2026, 2, 6)
    assert resolve_preset("Custom", custom_start=start, custom_end=end) == DateRange(start, end)
    with pytest.raises(DateRangeError, match="both"):
        resolve_preset("Custom", custom_start=start)
    with pytest.raises(DateRangeError, match="on or before"):
        resolve_preset("Custom", custom_start=end, custom_end=start)


def test_unknown_preset() -> None:
    with pytest.raises(DateRangeError, match="Unknown"):
        resolve_preset("Next Decade")


def test_range_includes_both_ends() -> None:
    period = DateRange(date(2026, 3, 1), date(2026, 3, 3))
    assert period.days == 3
    assert list(period) == [date(2026, 3, 1), date(2026, 3, 2), date(2026, 3, 3)]
    assert date(2026, 3, 3) in period
    assert date(2026, 3, 4) not in period


@pytest.mark.parametrize(
    ("today", "expected"),
    [
        (date(2026, 2, 28), 0),
        (date(2026, 3, 1), 1),
        (date(2026, 3, 18), 18),
        (date(2026, 3, 31), 31),
        (date(2026, 7, 1), 31),
    ],
)
def test_elapsed_days(today: date, expected: int) -> None:
    assert elapsed_days(month_range(WEDNESDAY), today) == expected


def test_add_months_clamps_to_month_end() -> None:
    assert add_months(date(2026, 1, 31), 1) == date(2026, 2, 28)
    assert add_months(date(2026, 1, 31), -2) == date(2025, 11, 30)
    assert add_months(date(2026, 12, 15), 1) == date(2027, 1, 15)


@pytest.mark.parametrize(
    ("start", "end", "minutes"),
    [
        (time(22, 30), time(6, 15), 465),
        (time(23, 59), time(0, 0), 1),
        (time(0, 0), time(23, 59), 1_439),
        (time(1, 0), time(8, 30), 450),
        (time(7, 0), time(7, 0), 0),
    ],
)
def test_duration_crosses_midnight(start: time, end: time, minutes: int) -> None:
    assert duration_minutes(start, end) == minutes


def test_duration_hours() -> None:
    assert duration_hours(time(22, 30), time(6, 15)) == Decimal("7.75")
