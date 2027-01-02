"""The daily health entry: one per day, with only what was logged."""

from __future__ import annotations

from datetime import date, time
from decimal import Decimal
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from app.core.constants import AuditAction, MetricKey
from app.core.date_utils import DateRange, duration_hours
from app.core.exceptions import ConfirmationRequiredError, NotFoundError, ValidationError
from app.database.session import session_scope
from app.models import HealthEntry, HealthMetricValue
from app.repositories.health_repository import HealthRepository
from app.schemas.health import HealthEntryInput, HealthEntryRead
from app.services.audit import column_values, record_audit
from app.services.health.values import clean_value, read_value

_TABLE = HealthEntry.__tablename__


def sleep_hours(sleep_start: time | None, wake_time: time | None) -> Decimal | None:
    """Hours slept, past midnight if need be. ``None`` until both times are known."""
    if sleep_start is None or wake_time is None:
        return None
    if sleep_start == wake_time:
        raise ValidationError("The times you slept and woke are the same", field="wake_time")
    return duration_hours(sleep_start, wake_time)


class HealthEntryService:
    def __init__(self, factory: sessionmaker[Session]) -> None:
        self._factory = factory

    def get(self, entry_id: int) -> HealthEntryRead:
        with self._factory() as session:
            return _to_read(_require(HealthRepository(session), entry_id))

    def on(self, day: date) -> HealthEntryRead | None:
        with self._factory() as session:
            entry = HealthRepository(session).entry_on(day)
            return None if entry is None else _to_read(entry)

    def entries(self, period: DateRange) -> list[HealthEntryRead]:
        """Newest first. Days without an entry are left out."""
        with self._factory() as session:
            return [_to_read(entry) for entry in HealthRepository(session).entries(period)]

    def create(self, data: HealthEntryInput, *, today: date | None = None) -> HealthEntryRead:
        with session_scope(self._factory) as session:
            return _to_read(insert_entry(session, data, today or date.today()))

    def update(
        self, entry_id: int, data: HealthEntryInput, *, today: date | None = None
    ) -> HealthEntryRead:
        """Replace a day's entry. Values of hidden metrics stay unless new ones are given."""
        with session_scope(self._factory) as session:
            repository = HealthRepository(session)
            entry = _require(repository, entry_id)
            _require_day(repository, data.entry_date, today or date.today(), entry)
            old = _snapshot(entry)
            entry.entry_date = data.entry_date
            fill_entry(repository, entry, data)
            session.flush()
            record_audit(session, AuditAction.UPDATE, _TABLE, entry_id, old, _snapshot(entry))
            return _to_read(entry)

    def delete(self, entry_id: int, *, confirmed: bool = False) -> None:
        with session_scope(self._factory) as session:
            entry = _require(HealthRepository(session), entry_id)
            if not confirmed:
                day = entry.entry_date
                raise ConfirmationRequiredError(
                    f"Delete everything logged on {day.day} {day:%B %Y}?"
                )
            record_audit(session, AuditAction.DELETE, _TABLE, entry_id, _snapshot(entry), None)
            session.delete(entry)


def insert_entry(session: Session, data: HealthEntryInput, today: date) -> HealthEntry:
    """Check, add and audit one day, in a transaction that the caller owns."""
    repository = HealthRepository(session)
    _require_day(repository, data.entry_date, today)
    entry = HealthEntry(entry_date=data.entry_date)
    fill_entry(repository, entry, data)
    session.add(entry)
    session.flush()
    record_audit(session, AuditAction.CREATE, _TABLE, entry.id, None, _snapshot(entry))
    return entry


def fill_entry(repository: HealthRepository, entry: HealthEntry, data: HealthEntryInput) -> None:
    """Put the values of ``data`` on ``entry``, checking each against its metric."""
    metrics = {metric.metric_key: metric for metric in repository.metrics()}
    unknown = data.values.keys() - metrics.keys()
    if unknown:
        raise ValidationError(f"There is no metric called “{min(unknown)}”")
    given: dict[str, Any] = {k: v for k, v in data.values.items() if v is not None}
    typed_sleep = MetricKey.SLEEP in given
    if metrics[MetricKey.SLEEP].is_active or data.sleep_start or data.wake_time:
        entry.sleep_start, entry.wake_time = data.sleep_start, data.wake_time
        if not typed_sleep:
            hours = sleep_hours(data.sleep_start, data.wake_time)
            if hours is not None:
                given[MetricKey.SLEEP] = hours

    cleaned = {key: clean_value(metrics[key], value) for key, value in given.items()}
    rows = {row.metric_id: row for row in entry.values}
    for key, metric in metrics.items():
        row = rows.get(metric.id)
        if key in cleaned:
            if row is None:
                row = HealthMetricValue(metric_id=metric.id, metric=metric)
                entry.values.append(row)
            value = cleaned[key]
            row.value_number = None if isinstance(value, str) else value
            row.value_text = value if isinstance(value, str) else None
            row.is_manual_override = key == MetricKey.SLEEP and typed_sleep
        elif row is not None and (metric.is_active or key in data.values):
            entry.values.remove(row)
    entry.notes = data.notes
    if not (entry.values or entry.notes or entry.sleep_start or entry.wake_time):
        raise ValidationError("Fill in at least one thing for this day")


def _require(repository: HealthRepository, entry_id: int) -> HealthEntry:
    entry = repository.entry(entry_id)
    if entry is None:
        raise NotFoundError("That entry no longer exists")
    return entry


def _require_day(
    repository: HealthRepository, day: date, today: date, entry: HealthEntry | None = None
) -> None:
    if day > today:
        raise ValidationError("An entry cannot be for a day still to come", field="entry_date")
    other = repository.entry_on(day)
    if other is not None and other is not entry:
        raise ValidationError(f"{day.day} {day:%B %Y} already has an entry", field="entry_date")


def _snapshot(entry: HealthEntry) -> dict[str, Any]:
    values = {row.metric.metric_key: read_value(row) for row in entry.values}
    return column_values(entry) | {"values": values}


def _to_read(entry: HealthEntry) -> HealthEntryRead:
    return HealthEntryRead(
        id=entry.id,
        entry_date=entry.entry_date,
        sleep_start=entry.sleep_start,
        wake_time=entry.wake_time,
        sleep_is_manual=any(row.is_manual_override for row in entry.values),
        values={row.metric.metric_key: read_value(row) for row in entry.values},
        notes=entry.notes,
    )
