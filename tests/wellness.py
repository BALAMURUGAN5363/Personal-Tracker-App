"""Short ways to log health in a test database. All values are invented."""

from __future__ import annotations

from datetime import date, time

from app.schemas.health import HealthEntryInput, HealthEntryRead
from app.services.health import HealthServices

# "Today" for every health test that depends on it.
TODAY = date(2026, 3, 20)


def log(
    health: HealthServices,
    day: int,
    *,
    month: int = 3,
    asleep: time | None = None,
    awake: time | None = None,
    notes: str | None = None,
    **values: object,
) -> HealthEntryRead:
    """Log a day of 2026, by default in March."""
    return health.entries.create(
        HealthEntryInput(
            entry_date=date(2026, month, day),
            sleep_start=asleep,
            wake_time=awake,
            values=values,
            notes=notes,
        ),
        today=date(2026, 12, 31),
    )


def metric_id(health: HealthServices, key: str) -> int:
    return next(m.id for m in health.metrics.metrics() if m.metric_key == key)
