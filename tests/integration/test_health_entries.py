from __future__ import annotations

from datetime import date, time

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.constants import AuditAction, GoalPeriod, HealthGoalType, MetricDataType
from app.core.exceptions import ConfirmationRequiredError, NotFoundError, ValidationError
from app.models import AuditLog, HealthEntry, HealthMetricValue
from app.schemas.health import HealthEntryInput, HealthGoalInput, MetricInput
from app.services.health import HealthServices
from tests.ledger import MARCH
from tests.wellness import TODAY, log, metric_id


def _count(factory: sessionmaker[Session], model: type) -> int:
    with factory() as session:
        return session.scalar(select(func.count()).select_from(model)) or 0


# --- Entries --------------------------------------------------------------------------


def test_full_day_round_trip(health: HealthServices) -> None:
    values = {
        "weight_kg": 72.2,
        "steps": 6400,
        "water_l": 1.8,
        "workout_type": "Strength Training",
        "workout_min": 45,
        "calories_intake": 2150,
        "mood": 3,
        "sleep_quality": 4,
        "energy_level": 4,
        "stress_level": 2,
        "screen_time_hrs": 3.5,
    }
    saved = log(health, 5, asleep=time(23, 30), awake=time(6, 18), notes=" Sore legs ", **values)
    assert health.entries.get(saved.id) == saved
    assert saved.values == values | {"sleep_hrs": 6.8}
    assert type(saved.values["steps"]) is int
    assert (saved.notes, saved.sleep_is_manual) == ("Sore legs", False)
    assert health.entries.on(date(2026, 3, 5)) == saved
    assert health.entries.on(date(2026, 3, 6)) is None


def test_typed_sleep_wins_over_the_times(health: HealthServices) -> None:
    saved = log(health, 5, asleep=time(22), awake=time(6), sleep_hrs=7.25)
    assert saved.values["sleep_hrs"] == 7.25
    assert saved.sleep_is_manual
    data = HealthEntryInput(entry_date=saved.entry_date, sleep_start=time(22), wake_time=time(6))
    assert health.entries.update(saved.id, data).values == {"sleep_hrs": 8.0}
    assert not health.entries.get(saved.id).sleep_is_manual


def test_partial_days_store_only_what_was_given(
    health: HealthServices, factory: sessionmaker[Session]
) -> None:
    assert log(health, 1, water_l=0).values == {"water_l": 0.0}
    assert log(health, 2, notes="Travelling").values == {}
    started = log(health, 3, asleep=time(23))
    assert (started.sleep_start, started.wake_time, started.values) == (time(23), None, {})
    assert log(health, 4, steps=10, mood=None, workout_type=" ").values == {"steps": 10}
    assert _count(factory, HealthMetricValue) == 2


def test_empty_day_is_refused(health: HealthServices, factory: sessionmaker[Session]) -> None:
    with pytest.raises(ValidationError, match="at least one"):
        log(health, 1, mood=None, notes="  ")
    assert _count(factory, HealthEntry) == 0


@pytest.mark.parametrize(
    ("values", "message"),
    [
        ({"mood": 6}, "at most 5"),
        ({"mood": 2.5}, "whole number"),
        ({"weight_kg": 0}, "at least 1"),
        ({"steps": -1}, "at least 0"),
        ({"sleep_hrs": 25}, "at most 24"),
        ({"steps": True}, "a number"),
        ({"steps": "many"}, "a number"),
        ({"water_l": float("nan")}, "a number"),
        ({"workout_type": "Chess"}, "no choice"),
        ({"unknown": 1}, "no metric"),
    ],
)
def test_bad_values_are_refused(
    health: HealthServices,
    factory: sessionmaker[Session],
    values: dict[str, object],
    message: str,
) -> None:
    with pytest.raises(ValidationError, match=message):
        log(health, 1, **values)
    assert _count(factory, HealthEntry) == 0


def test_one_entry_a_day_and_none_in_the_future(health: HealthServices) -> None:
    first, second = log(health, 1, steps=1), log(health, 2, steps=2)
    with pytest.raises(ValidationError, match="already has an entry"):
        log(health, 1, steps=3)
    moved = HealthEntryInput(entry_date=first.entry_date, values={"steps": 2})
    with pytest.raises(ValidationError, match="already has an entry"):
        health.entries.update(second.id, moved)
    later = HealthEntryInput(entry_date=date(2026, 3, 21), values={"steps": 1})
    with pytest.raises(ValidationError, match="still to come"):
        health.entries.create(later, today=TODAY)


def test_update_replaces_moves_and_clears(health: HealthServices) -> None:
    entry = log(health, 1, steps=1, mood=3)
    data = HealthEntryInput(entry_date=date(2026, 3, 4), values={"steps": 5})
    updated = health.entries.update(entry.id, data)
    assert (updated.entry_date, updated.values) == (date(2026, 3, 4), {"steps": 5})
    assert [e.id for e in health.entries.entries(MARCH)] == [entry.id]


def test_hidden_metrics_keep_their_values(health: HealthServices) -> None:
    entry = log(health, 1, asleep=time(22), awake=time(6), steps=1, mood=3)
    for key in ("mood", "sleep_hrs"):
        health.metrics.set_active(metric_id(health, key), False)
    data = HealthEntryInput(entry_date=entry.entry_date, values={"steps": 2})
    updated = health.entries.update(entry.id, data)
    assert updated.values == {"steps": 2, "mood": 3, "sleep_hrs": 8.0}
    assert updated.sleep_start == time(22)


def test_delete_asks_first_and_is_audited(
    health: HealthServices, factory: sessionmaker[Session]
) -> None:
    entry = log(health, 1, asleep=time(22), awake=time(6))
    with pytest.raises(ConfirmationRequiredError, match="1 March 2026"):
        health.entries.delete(entry.id)
    health.entries.delete(entry.id, confirmed=True)
    assert _count(factory, HealthMetricValue) == 0
    with pytest.raises(NotFoundError):
        health.entries.get(entry.id)
    with factory() as session:
        audit = session.scalars(select(AuditLog).order_by(AuditLog.id)).all()
        assert [row.action for row in audit] == [AuditAction.CREATE, AuditAction.DELETE]
        assert audit[1].old_values["values"] == {"sleep_hrs": 8.0}
        assert audit[1].old_values["sleep_start"] == "22:00:00"


# --- Metrics --------------------------------------------------------------------------


def test_custom_metric_can_be_logged(health: HealthServices) -> None:
    created = health.metrics.create(
        MetricInput(
            display_name="Caffeine (mg)",
            data_type=MetricDataType.INTEGER,
            unit="mg",
            min_value=0,
            max_value=1000,
        )
    )
    metric = health.metrics.metric(created)
    assert (metric.metric_key, metric.is_system, metric.category) == (
        "caffeine_mg",
        False,
        "Custom",
    )
    assert health.metrics.metrics()[-1] == metric
    assert log(health, 1, caffeine_mg=120).values == {"caffeine_mg": 120}
    assert health.metrics.metric(created).days_logged == 1
    with pytest.raises(ValidationError, match="at most 1000"):
        log(health, 2, caffeine_mg=1001)
    assert health.analytics.stats("caffeine_mg", MARCH).average == 120


@pytest.mark.parametrize(
    ("kind", "extra", "value"),
    [
        (MetricDataType.BOOLEAN, {}, False),
        (MetricDataType.TEXT, {}, "Something"),
        (MetricDataType.CATEGORY, {"options": ("Good", "Bad")}, "Bad"),
        (MetricDataType.RATING, {"min_value": 1, "max_value": 10}, 10),
        (MetricDataType.DECIMAL, {}, -1.5),
    ],
)
def test_every_type_round_trips(
    health: HealthServices, kind: MetricDataType, extra: dict[str, object], value: object
) -> None:
    health.metrics.create(
        MetricInput(display_name="Mine", metric_key="mine", data_type=kind, **extra)
    )
    assert log(health, 1, mine=value).values == {"mine": value}


def test_names_and_keys_are_unique(health: HealthServices) -> None:
    with pytest.raises(ValidationError, match="already a metric"):
        health.metrics.create(MetricInput(display_name="steps"))
    with pytest.raises(ValidationError, match="already used"):
        health.metrics.create(MetricInput(display_name="Walks", metric_key="steps"))
    keys = [
        health.metrics.metric(health.metrics.create(MetricInput(display_name=name))).metric_key
        for name in ("Tea!", "Tea?", "123", "காபி")
    ]
    assert keys == ["tea", "tea_2", "metric_123", "metric"]


def _as_input(health: HealthServices, key: str, **changes: object) -> MetricInput:
    metric = health.metrics.metric(metric_id(health, key))
    fields = metric.model_dump(include=set(MetricInput.model_fields))
    return MetricInput(**(fields | changes))


def test_built_in_metrics_are_protected(health: HealthServices) -> None:
    steps = metric_id(health, "steps")
    health.metrics.update(steps, _as_input(health, "steps", default_target=10_000))
    assert health.metrics.metric(steps).default_target == 10_000
    with pytest.raises(ValidationError, match="fixed"):
        health.metrics.update(steps, _as_input(health, "steps", unit="paces"))
    with pytest.raises(ValidationError, match="key"):
        health.metrics.update(steps, _as_input(health, "steps", metric_key="other"))
    with pytest.raises(ValidationError, match="hidden but not deleted"):
        health.metrics.delete(steps, confirmed=True)


def test_changes_must_fit_what_is_logged(health: HealthServices) -> None:
    log(health, 1, steps=500, workout_type="Yoga")
    with pytest.raises(ValidationError, match="1 logged value would"):
        health.metrics.update(
            metric_id(health, "steps"), _as_input(health, "steps", min_value=1000)
        )
    with pytest.raises(ValidationError, match="“Yoga” is used"):
        health.metrics.update(
            metric_id(health, "workout_type"), _as_input(health, "workout_type", options=("Gym",))
        )
    mine = health.metrics.create(MetricInput(display_name="Mine"))
    health.metrics.update(mine, MetricInput(display_name="Mine", data_type="integer"))
    log(health, 2, mine=1)
    with pytest.raises(ValidationError, match="type is fixed"):
        health.metrics.update(mine, MetricInput(display_name="Mine", data_type="decimal"))


def test_deleting_a_metric_takes_its_values_and_goals(
    health: HealthServices, factory: sessionmaker[Session]
) -> None:
    mine = health.metrics.create(MetricInput(display_name="Mine"))
    log(health, 1, mine=1)
    kept = log(health, 2, mine=1, steps=5)
    health.goals.create(
        HealthGoalInput(
            metric_id=mine,
            name="Goal",
            goal_type=HealthGoalType.MINIMUM,
            target_min=1,
            period=GoalPeriod.DAILY,
            start_date=date(2026, 3, 1),
        )
    )
    with pytest.raises(ConfirmationRequiredError, match="2 logged values and 1 goal"):
        health.metrics.delete(mine)
    health.metrics.delete(mine, confirmed=True)
    assert [(e.id, e.values) for e in health.entries.entries(MARCH)] == [(kept.id, {"steps": 5})]
    assert health.goals.goals() == []
    assert "mine" not in {m.metric_key for m in health.metrics.metrics()}
