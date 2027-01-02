from __future__ import annotations

from datetime import date, time
from decimal import Decimal

import pytest

from app.core.constants import ChartType, GoalPeriod, HealthGoalType, MetricDataType
from app.core.date_utils import DateRange, parse_time, previous_period, year_earlier
from app.core.exceptions import ValidationError
from app.schemas.common import validated
from app.schemas.health import HabitInput, HealthGoalInput, MetricInput, Streak
from app.services.health.analytics_service import correlation
from app.services.health.entry_service import sleep_hours
from app.services.health.periods import period_number, streak_of
from app.services.health.values import average_of, share_of
from app.ui.components.health_charts import axis_ticks
from app.ui.labels import format_number


@pytest.mark.parametrize(
    ("start", "end", "hours"),
    [
        (time(22, 30), time(6, 15), "7.75"),
        (time(23, 59), time(0, 1), "0.03"),
        (time(0, 30), time(7, 0), "6.50"),
        (time(13, 0), time(14, 0), "1.00"),
        (time(0, 0), time(8, 0), "8.00"),
        (time(22, 0), time(0, 0), "2.00"),
    ],
)
def test_sleep_crosses_midnight(start: time, end: time, hours: str) -> None:
    assert sleep_hours(start, end) == Decimal(hours)


def test_sleep_needs_two_different_times() -> None:
    assert sleep_hours(None, time(6, 0)) is None
    assert sleep_hours(time(22, 0), None) is None
    with pytest.raises(ValidationError, match="the same"):
        sleep_hours(time(6, 0), time(6, 0))


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("22:30", time(22, 30)),
        ("2230", time(22, 30)),
        ("630", time(6, 30)),
        ("10:30 pm", time(22, 30)),
        ("12 am", time(0, 0)),
        ("12:05PM", time(12, 5)),
        ("6.15 a.m.", time(6, 15)),
        ("7", time(7, 0)),
        ("  ", None),
    ],
)
def test_parse_time(text: str, expected: time | None) -> None:
    assert parse_time(text) == expected


@pytest.mark.parametrize("text", ["24:00", "12:60", "13 pm", "0 am", "late", "22:3", "1:2:3"])
def test_parse_time_refuses_nonsense(text: str) -> None:
    with pytest.raises(ValidationError, match="not a time"):
        parse_time(text)


def test_averages_of_nothing_are_none() -> None:
    assert average_of([]) is None
    assert share_of(0, 0) is None
    assert average_of([72.2, 72.3, 72.3]) == Decimal("72.27")
    assert average_of([0, 0]) == 0


def test_streaks() -> None:
    assert streak_of([], 10) == Streak(current=0, longest=0)
    assert streak_of([8, 9, 10], 10) == Streak(current=3, longest=3)
    assert streak_of([8, 9], 10) == Streak(current=2, longest=2)  # Today is still open.
    assert streak_of([7, 8], 10) == Streak(current=0, longest=2)
    assert streak_of([1, 2, 3, 4, 7, 9, 10], 10) == Streak(current=2, longest=4)
    assert streak_of([10, 9, 9, 10], 10) == Streak(current=2, longest=2)


def test_period_numbers_follow_each_other_across_a_year() -> None:
    sunday, monday = date(2027, 1, 3), date(2027, 1, 4)
    assert period_number(monday, GoalPeriod.WEEKLY) == period_number(sunday, GoalPeriod.WEEKLY) + 1
    assert period_number(date(2026, 12, 28), GoalPeriod.WEEKLY) == period_number(
        sunday, GoalPeriod.WEEKLY
    )
    december, january = date(2026, 12, 31), date(2027, 1, 1)
    for period in (GoalPeriod.DAILY, GoalPeriod.MONTHLY):
        assert period_number(january, period) == period_number(december, period) + 1


def test_previous_period() -> None:
    def between(*days: tuple[int, int, int]) -> DateRange:
        return DateRange(date(*days[0]), date(*days[1]))

    march = between((2026, 3, 1), (2026, 3, 31))
    assert previous_period(march) == between((2026, 2, 1), (2026, 2, 28))
    quarter = between((2026, 1, 1), (2026, 3, 31))
    assert previous_period(quarter) == between((2025, 10, 1), (2025, 12, 31))
    week = between((2026, 3, 2), (2026, 3, 8))
    assert previous_period(week) == between((2026, 2, 23), (2026, 3, 1))
    leap = between((2028, 2, 1), (2028, 2, 29))
    assert year_earlier(leap) == between((2027, 2, 1), (2027, 2, 28))
    assert year_earlier(between((2029, 2, 1), (2029, 2, 28))).end == date(2028, 2, 29)


def test_correlation() -> None:
    rising = [(float(n), float(2 * n)) for n in range(10)]
    assert correlation(rising) == 1
    assert correlation([(a, -b) for a, b in rising]) == -1
    assert correlation(rising[:6]) is None
    assert correlation([(5.0, b) for _, b in rising]) is None
    assert correlation([]) is None


@pytest.mark.parametrize(
    "values",
    [
        {"display_name": " "},
        {"min_value": 5, "max_value": 1},
        {"min_value": 0, "max_value": 10, "default_target": 11},
        {"min_value": float("nan")},
        {"max_value": float("inf")},
        {"data_type": MetricDataType.INTEGER, "min_value": 0.5},
        {"data_type": MetricDataType.RATING, "min_value": 1, "max_value": 100},
        {"data_type": MetricDataType.RATING, "min_value": 3, "max_value": 3},
        {"data_type": MetricDataType.CATEGORY},
        {"data_type": MetricDataType.CATEGORY, "options": ("Tea", "tea")},
        {"data_type": MetricDataType.BOOLEAN, "default_target": 1},
        {"data_type": MetricDataType.TEXT, "chart_type": ChartType.LINE},
        {"options": ("a",)},
        {"metric_key": "Not a key"},
    ],
)
def test_invalid_metrics_are_refused(values: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        validated(MetricInput, **({"display_name": "Test"} | values))


def test_metric_defaults_follow_the_type() -> None:
    rating = MetricInput(display_name="Focus", data_type=MetricDataType.RATING)
    assert (rating.min_value, rating.max_value, rating.chart_type) == (1, 5, ChartType.LINE)
    text = MetricInput(display_name="Dream", data_type=MetricDataType.TEXT)
    assert text.chart_type is ChartType.NONE


@pytest.mark.parametrize(
    "values",
    [
        {"goal_type": HealthGoalType.MINIMUM},
        {"goal_type": HealthGoalType.MINIMUM, "target_min": 1, "target_max": 2},
        {"goal_type": HealthGoalType.RANGE, "target_min": 3, "target_max": 2},
        {"goal_type": HealthGoalType.BOOLEAN, "target_min": 1},
        {"goal_type": HealthGoalType.BOOLEAN, "end_date": date(2025, 1, 1)},
    ],
)
def test_invalid_goals_are_refused(values: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        validated(HealthGoalInput, metric_id=1, name="Test", start_date=date(2026, 1, 1), **values)


def test_habit_counts_fit_the_period() -> None:
    with pytest.raises(ValidationError, match="at most 7"):
        validated(
            HabitInput,
            name="Gym",
            start_date=date(2026, 1, 1),
            period=GoalPeriod.WEEKLY,
            target_count=8,
        )


def test_format_number() -> None:
    assert format_number(None) == "N/A"
    assert format_number(Decimal("72.20")) == "72.2"
    assert format_number(Decimal("7827.58")) == "7,828"
    assert format_number(194_000) == "1,94,000"
    assert format_number(0) == "0"
    assert format_number(Decimal("-0.001")) == "0"


@pytest.mark.parametrize(
    ("low", "high"), [("0", "0"), ("71.4", "72.4"), ("1", "5"), ("0", "11250"), ("-3", "0.5")]
)
def test_axis_covers_the_values(low: str, high: str) -> None:
    ticks = axis_ticks(Decimal(low), Decimal(high))
    assert 2 <= len(ticks) <= 5
    assert ticks[0] <= Decimal(low) and ticks[-1] >= Decimal(high)
    assert len({b - a for a, b in zip(ticks, ticks[1:], strict=False)}) == 1
