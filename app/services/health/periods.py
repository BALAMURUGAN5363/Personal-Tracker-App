"""Days, weeks and months as countable steps, and the streaks made of them."""

from __future__ import annotations

from collections.abc import Collection, Iterator
from datetime import date, timedelta

from app.core.constants import GoalPeriod
from app.core.date_utils import DateRange, month_range
from app.schemas.health import Streak


def period_around(day: date, period: GoalPeriod) -> DateRange:
    """The day, the Monday-to-Sunday week or the calendar month that contains ``day``."""
    if period is GoalPeriod.DAILY:
        return DateRange(day, day)
    if period is GoalPeriod.WEEKLY:
        monday = day - timedelta(days=day.weekday())
        return DateRange(monday, monday + timedelta(days=6))
    return month_range(day)


def period_number(day: date, period: GoalPeriod) -> int:
    """A number that goes up by one with each day, week or month."""
    if period is GoalPeriod.DAILY:
        return day.toordinal()
    if period is GoalPeriod.WEEKLY:
        return (day.toordinal() - 1) // 7
    return day.year * 12 + day.month


def periods_in(span: DateRange, period: GoalPeriod) -> Iterator[DateRange]:
    """Every day, week or month that touches ``span``, whole ones, oldest first."""
    step = period_around(span.start, period)
    while step.start <= span.end:
        yield step
        step = period_around(step.end + timedelta(days=1), period)


def streak_of(achieved: Collection[int], now: int) -> Streak:
    """Runs of consecutive periods, given by number.

    The period under way does not break the current streak until it is over.
    """
    done = set(achieved)
    longest = run = 0
    previous: int | None = None
    for number in sorted(done):
        run = run + 1 if previous is not None and number == previous + 1 else 1
        longest = max(longest, run)
        previous = number
    current, number = 0, now if now in done else now - 1
    while number in done:
        current += 1
        number -= 1
    return Streak(current=current, longest=longest)
