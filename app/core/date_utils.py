"""Date presets, elapsed days and durations that cross midnight.

Ranges include both ends. "This" presets cover the whole calendar period, including days
still to come; use :func:`elapsed_days` for averages and projections to date.
"""

from __future__ import annotations

import calendar
import re
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, time, timedelta
from decimal import Decimal
from enum import StrEnum

from app.core.exceptions import DateRangeError, ValidationError

_MINUTES_PER_DAY = 24 * 60


class DatePreset(StrEnum):
    TODAY = "Today"
    YESTERDAY = "Yesterday"
    THIS_WEEK = "This Week"
    LAST_WEEK = "Last Week"
    THIS_MONTH = "This Month"
    PREVIOUS_MONTH = "Previous Month"
    LAST_3_MONTHS = "Last 3 Months"
    LAST_6_MONTHS = "Last 6 Months"
    THIS_YEAR = "This Year"
    CUSTOM = "Custom"


@dataclass(frozen=True, slots=True)
class DateRange:
    """A date range that includes both ``start`` and ``end``."""

    start: date
    end: date

    def __post_init__(self) -> None:
        if self.start > self.end:
            raise DateRangeError("Start date must be on or before the end date")

    @property
    def days(self) -> int:
        return (self.end - self.start).days + 1

    def __contains__(self, day: date) -> bool:
        return self.start <= day <= self.end

    def __iter__(self) -> Iterator[date]:
        return (self.start + timedelta(days=offset) for offset in range(self.days))


def days_in_month(day: date) -> int:
    return calendar.monthrange(day.year, day.month)[1]


def month_range(day: date) -> DateRange:
    """The calendar month that contains ``day``."""
    return DateRange(day.replace(day=1), day.replace(day=days_in_month(day)))


def quarter_range(day: date) -> DateRange:
    """The calendar quarter that contains ``day``: January to March, and so on."""
    start = day.replace(month=(day.month - 1) // 3 * 3 + 1, day=1)
    return DateRange(start, month_range(add_months(start, 2)).end)


def add_months(day: date, months: int) -> date:
    """Shift by whole months, clamping to the last day (31 Jan + 1 month = 28/29 Feb)."""
    index = day.year * 12 + day.month - 1 + months
    first = date(index // 12, index % 12 + 1, 1)
    return first.replace(day=min(day.day, days_in_month(first)))


def resolve_preset(
    preset: DatePreset | str,
    *,
    today: date | None = None,
    custom_start: date | None = None,
    custom_end: date | None = None,
    week_start: int = calendar.MONDAY,
) -> DateRange:
    """Turn a preset into a concrete range.

    "Last 3 Months" and "Last 6 Months" are whole calendar months ending with the current
    one, so in December "Last 3 Months" is 1 October to 31 December.
    """
    try:
        preset = DatePreset(preset)
    except ValueError as exc:
        raise DateRangeError(f"Unknown date preset: {preset!r}") from exc
    today = today or date.today()

    match preset:
        case DatePreset.TODAY:
            return DateRange(today, today)
        case DatePreset.YESTERDAY:
            yesterday = today - timedelta(days=1)
            return DateRange(yesterday, yesterday)
        case DatePreset.THIS_WEEK | DatePreset.LAST_WEEK:
            start = today - timedelta(days=(today.weekday() - week_start) % 7)
            if preset is DatePreset.LAST_WEEK:
                start -= timedelta(days=7)
            return DateRange(start, start + timedelta(days=6))
        case DatePreset.THIS_MONTH:
            return month_range(today)
        case DatePreset.PREVIOUS_MONTH:
            return month_range(add_months(today, -1))
        case DatePreset.LAST_3_MONTHS | DatePreset.LAST_6_MONTHS:
            months = 3 if preset is DatePreset.LAST_3_MONTHS else 6
            start = add_months(today.replace(day=1), 1 - months)
            return DateRange(start, month_range(today).end)
        case DatePreset.THIS_YEAR:
            return DateRange(date(today.year, 1, 1), date(today.year, 12, 31))
        case DatePreset.CUSTOM:
            if custom_start is None or custom_end is None:
                raise DateRangeError("A custom range needs both a start and an end date")
            return DateRange(custom_start, custom_end)


def elapsed_days(period: DateRange, today: date | None = None) -> int:
    """Days of ``period`` that have started, counting today. Zero for a future period."""
    today = today or date.today()
    if today < period.start:
        return 0
    return (min(today, period.end) - period.start).days + 1


def previous_period(period: DateRange) -> DateRange:
    """The period of the same length just before. Whole months give the months before them."""
    if period.start.day == 1 and period.end.day == days_in_month(period.end):
        months = (period.end.year - period.start.year) * 12 + period.end.month - period.start.month
        return DateRange(add_months(period.start, -months - 1), period.start - timedelta(days=1))
    return DateRange(period.start - timedelta(days=period.days), period.start - timedelta(days=1))


def year_earlier(period: DateRange) -> DateRange:
    """The same dates last year. A range that ends with February still does."""
    start, end = add_months(period.start, -12), add_months(period.end, -12)
    if period.end.day == days_in_month(period.end):
        end = end.replace(day=days_in_month(end))
    return DateRange(start, end)


_TIME = re.compile(r"(\d{1,2})(?:[:.]?(\d{2}))?\s*([ap])?\.?(?:m\.?)?", re.IGNORECASE)


def parse_time(text: str) -> time | None:
    """Read a time of day such as ``22:30``, ``2230`` or ``10:30 pm``. Blank gives ``None``."""
    text = text.strip()
    if not text:
        return None
    match = _TIME.fullmatch(text)
    if match:
        hour, minute, half = int(match[1]), int(match[2] or 0), (match[3] or "").lower()
        if half and 1 <= hour <= 12:
            hour = hour % 12 + (12 if half == "p" else 0)
        elif half:
            hour = 99
        if hour < 24 and minute < 60:
            return time(hour, minute)
    raise ValidationError(f"“{text}” is not a time. Use a form like 22:30 or 10:30 pm")


def duration_minutes(start: time, end: time) -> int:
    """Minutes from ``start`` to ``end``, rolling into the next day if ``end`` is earlier.

    Equal times mean zero minutes. Seconds are ignored.
    """
    if not all(isinstance(value, time) for value in (start, end)):
        raise ValidationError("Start and end must be times of day")
    minutes = (end.hour * 60 + end.minute) - (start.hour * 60 + start.minute)
    return minutes % _MINUTES_PER_DAY


def duration_hours(start: time, end: time) -> Decimal:
    """Hours between two times of day, to two decimals: 22:30 to 06:15 is ``7.75``."""
    return (Decimal(duration_minutes(start, end)) / 60).quantize(Decimal("0.01"))
