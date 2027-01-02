"""Datasheet figures, rolling averages, comparisons and exploratory links.

Every average is over the days that have a value, never over empty ones, and is ``None``
when there are none.
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Mapping
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from statistics import fmean

from sqlalchemy.orm import Session, sessionmaker

from app.core.constants import (
    DEFAULT_STEPS_TARGET,
    GoalPeriod,
    MetricDataType,
    MetricKey,
    PreferredDirection,
)
from app.core.date_utils import DateRange
from app.core.exceptions import NotFoundError
from app.models import HealthMetric
from app.repositories.health_repository import HealthRepository
from app.schemas.health import (
    CorrelationRead,
    HealthSummary,
    MetricComparison,
    MetricStats,
    RollingAverage,
    Streak,
    TrendPoint,
)
from app.services.health.periods import period_number, streak_of
from app.services.health.values import average_of, exact, total_of

type Numbers = Mapping[date, float]

_SUMMARY_KEYS = (
    MetricKey.WEIGHT,
    MetricKey.SLEEP,
    MetricKey.STEPS,
    MetricKey.WATER,
    MetricKey.WORKOUT_MIN,
    MetricKey.CALORIES,
    MetricKey.MOOD,
)
# Fewer days than this say nothing worth showing.
MIN_CORRELATION_DAYS = 7
CAUSATION_NOTE = (
    "Exploratory only. Two things moving together does not show that one causes the other."
)
# Title, the two metrics, days from the first to the second, and how days were paired.
# Sleep is logged on the day of waking, so a day's screen time meets the next day's sleep.
CORRELATIONS = (
    (
        "Sleep and energy",
        MetricKey.SLEEP,
        MetricKey.ENERGY,
        0,
        "The night's sleep with energy on the day after it",
    ),
    (
        "Screen time and sleep",
        MetricKey.SCREEN_TIME,
        MetricKey.SLEEP,
        1,
        "A day's screen time with the sleep that followed",
    ),
)


class HealthAnalyticsService:
    def __init__(self, factory: sessionmaker[Session]) -> None:
        self._factory = factory

    def summary(self, period: DateRange, *, today: date | None = None) -> HealthSummary:
        today = today or date.today()
        last = min(period.end, today)
        with self._factory() as session:
            repository = HealthRepository(session)
            logged = repository.daily_values(
                _SUMMARY_KEYS, DateRange(period.start - timedelta(days=30), period.end)
            )
            steps_metric = repository.metric_by_key(MetricKey.STEPS)
            dates = set(repository.entry_dates(period))
            first = repository.first_entry_date()
        target = int((steps_metric and steps_metric.default_target) or DEFAULT_STEPS_TARGET)
        by_day = {key: _numbers(logged[key]) for key in _SUMMARY_KEYS}
        inside = {
            key: [number for day, number in days.items() if day in period]
            for key, days in by_day.items()
        }
        steps = inside[MetricKey.STEPS]
        return HealthSummary(
            average_weight_kg=average_of(inside[MetricKey.WEIGHT]),
            average_sleep_hrs=average_of(inside[MetricKey.SLEEP]),
            total_steps=int(total_of(steps)),
            average_daily_steps=average_of(steps),
            days_at_steps_target=sum(count >= target for count in steps),
            steps_target=target,
            average_water_l=average_of(inside[MetricKey.WATER]),
            total_workout_min=int(total_of(inside[MetricKey.WORKOUT_MIN])),
            average_calories_intake=average_of(inside[MetricKey.CALORIES]),
            average_mood=average_of(inside[MetricKey.MOOD]),
            rolling={
                key: RollingAverage(
                    last_7=_rolling(days, last, 7), last_30=_rolling(days, last, 30)
                )
                for key, days in by_day.items()
            },
            days_logged=len(dates),
            missing_days=_missing(period, dates, first, today),
        )

    def trend(
        self, metric_key: str, period: DateRange, *, today: date | None = None
    ) -> list[TrendPoint]:
        """Each day so far, with the averages of the 7 and 30 days up to it."""
        last = min(period.end, today or date.today())
        if last < period.start:
            return []
        logged = self._logged(metric_key, DateRange(period.start - timedelta(days=30), last))
        return [
            TrendPoint(
                day=day,
                value=exact(logged[day]) if day in logged else None,
                average_7=_rolling(logged, day, 7),
                average_30=_rolling(logged, day, 30),
            )
            for day in DateRange(period.start, last)
        ]

    def stats(self, metric_key: str, period: DateRange) -> MetricStats:
        with self._factory() as session:
            repository = HealthRepository(session)
            metric = _require(repository, metric_key)
            values = list(repository.daily_values([metric_key], period)[metric_key].values())
        numbers = [value for value in values if not isinstance(value, str)]
        counts: dict[str, int] = {}
        if metric.data_type is MetricDataType.CATEGORY:
            found = Counter(str(value) for value in values)
            counts = {name: found[name] for name in metric.options or [] if found[name]}
        elif metric.data_type is MetricDataType.BOOLEAN:
            yes = sum(number == 1 for number in numbers)
            counts = {"Yes": yes, "No": len(numbers) - yes} if numbers else {}
        return MetricStats(
            start=period.start,
            end=period.end,
            days_logged=len(values),
            average=average_of(numbers),
            total=total_of(numbers) if numbers else None,
            lowest=exact(min(numbers)) if numbers else None,
            highest=exact(max(numbers)) if numbers else None,
            counts=counts,
        )

    def compare(self, metric_key: str, period: DateRange, other: DateRange) -> MetricComparison:
        current, previous = self.stats(metric_key, period), self.stats(metric_key, other)
        with self._factory() as session:
            direction = _require(HealthRepository(session), metric_key).preferred_direction
        change = percent = None
        if current.average is not None and previous.average is not None:
            change = current.average - previous.average
            if previous.average:
                percent = (change * 100 / abs(previous.average)).quantize(
                    Decimal("0.1"), rounding=ROUND_HALF_UP
                )
        better = None
        if change and direction is not PreferredDirection.NEUTRAL:
            better = (change > 0) is (direction is PreferredDirection.HIGHER)
        return MetricComparison(
            current=current, other=previous, change=change, change_percent=percent, is_better=better
        )

    def last_entry(self, *, until: date) -> date | None:
        """The latest day up to ``until`` with any entry at all."""
        with self._factory() as session:
            dates = HealthRepository(session).entry_dates()
        return max((day for day in dates if day <= until), default=None)

    def logging_streak(self, *, today: date | None = None) -> Streak:
        """Days in a row with any entry at all."""
        with self._factory() as session:
            dates = HealthRepository(session).entry_dates()
        return _day_streak(dates, today)

    def target_streak(self, metric_key: str, *, today: date | None = None) -> Streak | None:
        """Days in a row at the metric's target, or ``None`` if it has none to reach."""
        with self._factory() as session:
            metric = _require(HealthRepository(session), metric_key)
            target, direction = metric.default_target, metric.preferred_direction
        if target is None or direction is PreferredDirection.NEUTRAL:
            return None
        higher = direction is PreferredDirection.HIGHER
        logged = self._logged(metric_key)
        return _day_streak(
            [d for d, n in logged.items() if (n >= target if higher else n <= target)], today
        )

    def correlations(self, period: DateRange) -> list[CorrelationRead]:
        """Show :data:`CAUSATION_NOTE` wherever these are shown."""
        found = []
        for title, first, second, lag, pairing in CORRELATIONS:
            causes = self._logged(first, period)
            shifted = timedelta(days=lag)
            effects = self._logged(second, DateRange(period.start + shifted, period.end + shifted))
            pairs = [
                (number, effects[day + shifted])
                for day, number in causes.items()
                if day + shifted in effects
            ]
            coefficient = correlation(pairs)
            found.append(
                CorrelationRead(
                    title=title,
                    pairing=pairing,
                    days=len(pairs),
                    coefficient=coefficient,
                    strength=strength_text(coefficient, len(pairs)),
                )
            )
        return found

    def daily(self, metric_key: str, period: DateRange) -> dict[date, float]:
        """The number logged on each day that has one. Empty for a metric that is gone."""
        return dict(self._logged(metric_key, period))

    def _logged(self, metric_key: str, period: DateRange | None = None) -> Numbers:
        with self._factory() as session:
            return _numbers(
                HealthRepository(session).daily_values([metric_key], period)[metric_key]
            )


def correlation(pairs: list[tuple[float, float]]) -> Decimal | None:
    """Pearson's r, or ``None`` for too few pairs or when either side never changes."""
    if len(pairs) < MIN_CORRELATION_DAYS:
        return None
    left, right = [a for a, _ in pairs], [b for _, b in pairs]
    if min(left) == max(left) or min(right) == max(right):
        return None
    mean_left, mean_right = fmean(left), fmean(right)
    together = math.fsum((a - mean_left) * (b - mean_right) for a, b in pairs)
    spread = math.sqrt(
        math.fsum((a - mean_left) ** 2 for a in left)
        * math.fsum((b - mean_right) ** 2 for b in right)
    )
    if not spread:
        return None
    return Decimal(str(min(max(together / spread, -1.0), 1.0))).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )


def strength_text(coefficient: Decimal | None, days: int) -> str:
    if coefficient is None:
        if days < MIN_CORRELATION_DAYS:
            return f"Needs {MIN_CORRELATION_DAYS} days with both, has {days}"
        return "One of them never changed"
    size = abs(coefficient)
    if size < Decimal("0.2"):
        return "No clear link"
    word = "Weak" if size < Decimal("0.4") else "Moderate" if size < Decimal("0.7") else "Strong"
    return f"{word}, {'rise together' if coefficient > 0 else 'one rises as the other falls'}"


def _numbers(values: Mapping[date, float | str]) -> dict[date, float]:
    return {day: value for day, value in values.items() if not isinstance(value, str)}


def _rolling(logged: Numbers, last: date, days: int) -> Decimal | None:
    window = (last - timedelta(days=offset) for offset in range(days))
    return average_of([logged[day] for day in window if day in logged])


def _missing(
    period: DateRange, logged: set[date], first: date | None, today: date
) -> tuple[date, ...]:
    """Today is not missing yet, and nor is anything before tracking began."""
    if first is None:
        return ()
    start, end = max(period.start, first), min(period.end, today - timedelta(days=1))
    if start > end:
        return ()
    return tuple(day for day in DateRange(start, end) if day not in logged)


def _day_streak(days: list[date], today: date | None) -> Streak:
    daily = GoalPeriod.DAILY
    return streak_of(
        [period_number(day, daily) for day in days], period_number(today or date.today(), daily)
    )


def _require(repository: HealthRepository, metric_key: str) -> HealthMetric:
    metric = repository.metric_by_key(metric_key)
    if metric is None:
        raise NotFoundError("That metric no longer exists")
    return metric
