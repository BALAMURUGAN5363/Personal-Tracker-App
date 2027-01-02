from __future__ import annotations

from datetime import date, time, timedelta
from decimal import Decimal

import pytest

from app.core.constants import (
    GoalMeasure,
    GoalPeriod,
    HealthGoalState,
    HealthGoalType,
    MetricDataType,
    PreferredDirection,
)
from app.core.date_utils import DateRange
from app.core.exceptions import ConfirmationRequiredError, ValidationError
from app.schemas.health import (
    HabitInput,
    HealthEntryInput,
    HealthGoalInput,
    HealthGoalRead,
    MetricInput,
    RollingAverage,
    Streak,
)
from app.services.health import HealthServices
from tests.ledger import APRIL, MARCH
from tests.wellness import TODAY, log, metric_id

S = HealthGoalState


# --- Datasheet figures ----------------------------------------------------------------


def test_summary_matches_the_datasheet(health: HealthServices) -> None:
    log(health, 1, weight_kg=72.2, steps=6400, water_l=1.8, workout_min=45, calories_intake=2150)
    log(health, 2, weight_kg=72.0, steps=8000, water_l=2.5, mood=4, asleep=time(23), awake=time(6))
    log(health, 3, steps=9001, workout_min=30, mood=3, sleep_hrs=6.8)
    log(health, 1, month=4, steps=99_999, weight_kg=90)
    data = health.analytics.summary(MARCH, today=date(2026, 3, 4))
    assert data.average_weight_kg == Decimal("72.10")
    assert data.average_sleep_hrs == Decimal("6.90")
    assert data.total_steps == 23_401
    assert data.average_daily_steps == Decimal("7800.33")
    assert data.days_at_steps_target == 2
    assert data.average_water_l == Decimal("2.15")
    assert data.total_workout_min == 75
    assert data.average_calories_intake == 2150
    assert data.average_mood == Decimal("3.50")
    assert (data.days_logged, data.missing_days) == (3, ())


def test_empty_period_has_no_averages(health: HealthServices) -> None:
    data = health.analytics.summary(MARCH, today=TODAY)
    averages = [v for name, v in data if name.startswith("average_")]
    assert averages == [None] * 6
    assert (data.total_steps, data.total_workout_min, data.days_at_steps_target) == (0, 0, 0)
    assert set(data.rolling.values()) == {RollingAverage(last_7=None, last_30=None)}
    assert (data.days_logged, data.missing_days) == (0, ())
    stats = health.analytics.stats("steps", MARCH)
    assert (stats.average, stats.total, stats.lowest) == (None, None, None)
    result = health.analytics.compare("steps", MARCH, APRIL)
    assert (result.change, result.change_percent, result.is_better) == (None, None, None)
    assert all(link.coefficient is None for link in health.analytics.correlations(MARCH))
    assert health.analytics.logging_streak(today=TODAY) == Streak(current=0, longest=0)


def test_steps_target_can_be_changed(health: HealthServices) -> None:
    log(health, 1, steps=8500)
    steps = health.metrics.metric(metric_id(health, "steps"))
    fields = steps.model_dump(include=set(MetricInput.model_fields))
    health.metrics.update(steps.id, MetricInput(**(fields | {"default_target": 9000})))
    data = health.analytics.summary(MARCH, today=TODAY)
    assert (data.steps_target, data.days_at_steps_target) == (9000, 0)


def test_missing_days_start_with_the_first_entry(health: HealthServices) -> None:
    log(health, 15, steps=1)
    log(health, 18, notes="Only a note")
    data = health.analytics.summary(MARCH, today=TODAY)
    assert [day.day for day in data.missing_days] == [16, 17, 19]  # The 20th is not over.
    assert health.analytics.summary(APRIL, today=TODAY).missing_days == ()
    february = DateRange(date(2026, 2, 1), date(2026, 2, 28))
    assert health.analytics.summary(february, today=TODAY).missing_days == ()


def test_rolling_averages_reach_back_before_the_period(health: HealthServices) -> None:
    log(health, 1, month=2, steps=1000)  # 28 days before 1 March.
    log(health, 23, month=2, steps=4000)
    log(health, 1, steps=7000)
    log(health, 2, mood=3)
    points = health.analytics.trend("steps", MARCH, today=date(2026, 3, 3))
    assert [p.value for p in points] == [7000, None, None]
    assert [p.average_7 for p in points] == [5500, 7000, 7000]
    assert [p.average_30 for p in points] == [4000, 4000, 5500]
    assert health.analytics.trend("steps", APRIL, today=TODAY) == []
    rolling = health.analytics.summary(MARCH, today=date(2026, 3, 1)).rolling["steps"]
    assert (rolling.last_7, rolling.last_30) == (5500, 4000)


def test_comparison_knows_which_way_is_better(health: HealthServices) -> None:
    log(health, 1, steps=6000, screen_time_hrs=3, weight_kg=72)
    log(health, 1, month=4, steps=9000, screen_time_hrs=4.5, weight_kg=71)
    steps = health.analytics.compare("steps", APRIL, MARCH)
    assert (steps.change, steps.change_percent, steps.is_better) == (3000, Decimal("50.0"), True)
    assert health.analytics.compare("screen_time_hrs", APRIL, MARCH).is_better is False
    assert health.analytics.compare("weight_kg", APRIL, MARCH).is_better is None


def test_change_from_zero_has_no_percentage(health: HealthServices) -> None:
    log(health, 1, workout_min=0)
    log(health, 1, month=4, workout_min=30)
    result = health.analytics.compare("workout_min", APRIL, MARCH)
    assert (result.change, result.change_percent) == (30, None)


def test_answers_are_counted(health: HealthServices) -> None:
    health.metrics.create(MetricInput(display_name="Yoga", data_type=MetricDataType.BOOLEAN))
    log(health, 1, workout_type="Running", yoga=True)
    log(health, 2, workout_type="Yoga", yoga=False)
    log(health, 3, workout_type="Running")
    assert health.analytics.stats("workout_type", MARCH).counts == {"Running": 2, "Yoga": 1}
    yoga = health.analytics.stats("yoga", MARCH)
    assert (yoga.counts, yoga.average) == ({"Yes": 1, "No": 1}, Decimal("0.50"))


def test_links_pair_the_right_days(health: HealthServices) -> None:
    for day in range(1, 11):
        # Less sleep follows a day with more screen time.
        log(health, day, screen_time_hrs=day % 4, sleep_hrs=9 - (day - 1) % 4, energy_level=3)
    sleep, screen = health.analytics.correlations(MARCH)
    assert (sleep.days, sleep.coefficient, sleep.strength) == (
        10,
        None,
        "One of them never changed",
    )
    assert (screen.days, screen.coefficient) == (9, Decimal("-1.00"))
    assert screen.strength.startswith("Strong")
    short = DateRange(date(2026, 3, 1), date(2026, 3, 3))
    assert health.analytics.correlations(short)[0].strength == "Needs 7 days with both, has 3"


def test_target_and_logging_streaks(health: HealthServices) -> None:
    for day, steps in ((15, 9000), (16, 9000), (17, 9000), (18, 100), (19, 8000)):
        log(health, day, steps=steps)
    assert health.analytics.logging_streak(today=TODAY) == Streak(current=5, longest=5)
    assert health.analytics.target_streak("steps", today=TODAY) == Streak(current=1, longest=3)
    assert health.analytics.target_streak("weight_kg", today=TODAY) is None


# --- Habits ---------------------------------------------------------------------------


def _habit(health: HealthServices, **changes: object) -> int:
    values: dict[str, object] = {"name": "Stretch", "start_date": date(2026, 3, 1)}
    return health.habits.create(HabitInput(**(values | changes)))


def _tick(health: HealthServices, habit: int, *days: int) -> None:
    for day in days:
        health.habits.set_done(habit, date(2026, 3, day), today=TODAY)


def test_daily_habit_streaks(health: HealthServices) -> None:
    habit = _habit(health)
    _tick(health, habit, 2, 3, 4, 5, 18, 19)
    _tick(health, habit, 19)  # Twice is harmless.
    read = health.habits.habits(today=TODAY)[0]
    assert (read.is_done, read.done_in_period) == (False, 0)
    assert read.streak == Streak(current=2, longest=4)
    _tick(health, habit, 20)
    assert health.habits.habits(today=TODAY)[0].streak.current == 3
    health.habits.set_done(habit, date(2026, 3, 19), False, today=TODAY)
    assert health.habits.habits(today=TODAY)[0].streak == Streak(current=1, longest=4)
    assert not health.habits.habits(on=date(2026, 3, 19), today=TODAY)[0].is_done


def test_weekly_habit_needs_enough_days(health: HealthServices) -> None:
    habit = _habit(health, period=GoalPeriod.WEEKLY, target_count=2, start_date=date(2026, 3, 2))
    _tick(health, habit, 2, 8, 9, 10, 16)  # Weeks start on the 2nd, 9th and 16th.
    read = health.habits.habits(today=TODAY)[0]
    assert (read.done_in_period, read.streak) == (1, Streak(current=2, longest=2))
    result = health.habits.consistency(MARCH, today=TODAY)[0]
    assert (result.achieved, result.counted, result.percent) == (2, 2, 100)
    _tick(health, habit, 17)
    assert health.habits.consistency(MARCH, today=TODAY)[0].counted == 3


def test_consistency_counts_only_finished_days(health: HealthServices) -> None:
    habit = _habit(health, start_date=date(2026, 3, 16))
    _tick(health, habit, 16, 18)
    result = health.habits.consistency(MARCH, today=TODAY)[0]
    assert (result.achieved, result.counted, result.percent) == (2, 4, 50)
    assert health.habits.consistency(APRIL, today=TODAY)[0].percent is None
    health.habits.set_active(habit, False)
    assert health.habits.consistency(MARCH, today=TODAY) == []


def test_habit_dates_and_names_are_checked(health: HealthServices) -> None:
    habit = _habit(health, start_date=date(2026, 3, 5))
    with pytest.raises(ValidationError, match="starts on 5 March"):
        _tick(health, habit, 4)
    with pytest.raises(ValidationError, match="still to come"):
        _tick(health, habit, 21)
    with pytest.raises(ValidationError, match="already a habit"):
        _habit(health, name="stretch")
    _tick(health, habit, 6)
    with pytest.raises(ValidationError, match="already done"):
        health.habits.update(habit, HabitInput(name="Stretch", start_date=date(2026, 3, 7)))
    with pytest.raises(ConfirmationRequiredError):
        health.habits.delete(habit)
    health.habits.delete(habit, confirmed=True)
    assert health.habits.habits() == []


# --- Goals ----------------------------------------------------------------------------


def _goal(health: HealthServices, key: str, kind: HealthGoalType, **values: object) -> int:
    defaults: dict[str, object] = {"name": "Goal", "start_date": date(2026, 3, 1)}
    return health.goals.create(
        HealthGoalInput(metric_id=metric_id(health, key), goal_type=kind, **(defaults | values))
    )


def _state(health: HealthServices, goal: int, *, today: date = TODAY) -> HealthGoalState:
    current = health.goals.goal(goal, today=today).current
    assert current is not None
    return current.state


def test_daily_minimum(health: HealthServices) -> None:
    goal = _goal(health, "steps", HealthGoalType.MINIMUM, target_min=8000)
    assert _state(health, goal) is S.NO_DATA
    for day, steps in ((16, 9000), (17, 100), (18, 8000), (19, 8001), (20, 50)):
        log(health, day, steps=steps)
    read = health.goals.goal(goal, today=TODAY)
    assert _state(health, goal) is S.BEHIND
    assert (read.met_count, read.counted, read.success_percent) == (3, 4, 75)
    assert read.streak == Streak(current=2, longest=2)
    assert read.finished[0].period_start == date(2026, 3, 19)


def test_weekly_total_and_monthly_average(health: HealthServices) -> None:
    weekly = _goal(
        health,
        "workout_min",
        HealthGoalType.MINIMUM,
        target_min=100,
        period=GoalPeriod.WEEKLY,
        measure=GoalMeasure.TOTAL,
    )
    monthly = _goal(
        health,
        "sleep_hrs",
        HealthGoalType.RANGE,
        target_min=7,
        target_max=8,
        period=GoalPeriod.MONTHLY,
    )
    log(health, 1, workout_min=500)  # A Sunday: the goal misses most of that week.
    for day in (9, 11, 16, 17):
        log(health, day, workout_min=50, sleep_hrs=6.5 if day == 9 else 7.5)
    read = health.goals.goal(weekly, today=TODAY)
    assert read.current is not None
    assert (read.current.actual, read.current.state) == (100, S.MET)
    assert (read.met_count, read.counted) == (1, 1)
    assert read.streak == Streak(current=2, longest=2)
    sleep = health.goals.goal(monthly, today=TODAY).current
    assert sleep is not None
    assert (sleep.actual, sleep.state) == (Decimal("7.25"), S.ON_TRACK)


def test_maximum_is_missed_once_passed(health: HealthServices) -> None:
    goal = _goal(
        health,
        "screen_time_hrs",
        HealthGoalType.MAXIMUM,
        target_max=10,
        period=GoalPeriod.WEEKLY,
        measure=GoalMeasure.TOTAL,
    )
    log(health, 16, screen_time_hrs=6)
    assert _state(health, goal) is S.ON_TRACK
    log(health, 17, screen_time_hrs=5)
    assert _state(health, goal) is S.MISSED


def test_boolean_goals(health: HealthServices) -> None:
    for name, direction in (
        ("Meditated", PreferredDirection.HIGHER),
        ("Smoked", PreferredDirection.LOWER),
    ):
        health.metrics.create(
            MetricInput(
                display_name=name,
                data_type=MetricDataType.BOOLEAN,
                preferred_direction=direction,
            )
        )
    done = _goal(health, "meditated", HealthGoalType.BOOLEAN)
    avoided = _goal(health, "smoked", HealthGoalType.BOOLEAN)
    logged = _goal(health, "workout_type", HealthGoalType.BOOLEAN, period=GoalPeriod.WEEKLY)
    log(health, 19, meditated=False, smoked=False, workout_type="Yoga")
    log(health, 20, meditated=True, smoked=True)
    assert [_state(health, g) for g in (done, avoided, logged)] == [S.MET, S.MISSED, S.MET]
    assert health.goals.goal(done, today=TODAY).met_count == 0
    assert health.goals.goal(avoided, today=TODAY).met_count == 1


def test_new_target_leaves_finished_days_alone(health: HealthServices) -> None:
    goal = _goal(health, "steps", HealthGoalType.MINIMUM, target_min=5000)
    log(health, 18, steps=6000)
    log(health, 20, steps=6000)
    harder = _with(health.goals.goal(goal, today=TODAY), target_min=10_000)
    health.goals.update(goal, harder, today=TODAY)
    read = health.goals.goal(goal, today=TODAY)
    assert (read.met_count, read.counted) == (1, 1)
    assert _state(health, goal) is S.BEHIND
    log(health, 19, steps=5500)  # Filled in late, against the target of that day.
    assert health.goals.goal(goal, today=TODAY).met_count == 2
    tomorrow = health.goals.goal(goal, today=TODAY + timedelta(days=1))
    assert (tomorrow.met_count, tomorrow.counted) == (2, 3)


def _with(goal: HealthGoalRead, **changes: object) -> HealthGoalInput:
    names = set(HealthGoalInput.model_fields) - {"metric_id"}
    fields = goal.model_dump(include=names) | {"metric_id": goal.metric.id}
    return HealthGoalInput(**(fields | changes))


def test_goal_rules(health: HealthServices) -> None:
    goal = _goal(health, "steps", HealthGoalType.MINIMUM, target_min=1)
    read = health.goals.goal(goal, today=TODAY)
    with pytest.raises(ValidationError, match="fixed"):
        health.goals.update(goal, _with(read, period=GoalPeriod.WEEKLY))
    with pytest.raises(ValidationError, match="not a number"):
        _goal(health, "workout_type", HealthGoalType.MINIMUM, target_min=1)
    with pytest.raises(ValidationError, match="at most 5"):
        _goal(health, "mood", HealthGoalType.MINIMUM, target_min=6)
    with pytest.raises(ValidationError, match="not added up"):
        _goal(
            health,
            "mood",
            HealthGoalType.MINIMUM,
            target_min=20,
            period=GoalPeriod.WEEKLY,
            measure=GoalMeasure.TOTAL,
        )


def test_goal_outside_its_dates(health: HealthServices) -> None:
    ended = _goal(health, "steps", HealthGoalType.MINIMUM, target_min=1, end_date=date(2026, 3, 10))
    future = _goal(
        health, "steps", HealthGoalType.MINIMUM, target_min=1, start_date=date(2026, 4, 1)
    )
    log(health, 10, steps=5)
    log(health, 11, steps=5)
    read = health.goals.goal(ended, today=TODAY)
    assert (read.current, read.met_count, len(read.finished)) == (None, 1, 10)
    later = health.goals.goal(future, today=TODAY)
    assert (later.current, later.finished, later.success_percent) == (None, [], None)


def test_entries_of_other_days_do_not_leak(health: HealthServices) -> None:
    entry = log(health, 5, steps=10)
    health.entries.update(
        entry.id, HealthEntryInput(entry_date=date(2026, 2, 5), values={"steps": 10})
    )
    assert health.analytics.summary(MARCH, today=TODAY).total_steps == 0
