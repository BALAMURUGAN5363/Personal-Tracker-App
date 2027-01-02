"""Built-in metrics and the ones the user adds."""

from __future__ import annotations

import re
import unicodedata

from sqlalchemy.orm import Session, sessionmaker

from app.core.constants import AuditAction
from app.core.exceptions import ConfirmationRequiredError, NotFoundError, ValidationError
from app.database.session import session_scope
from app.models import HealthMetric
from app.repositories.health_repository import HealthRepository
from app.schemas.health import MetricInput, MetricRead
from app.services.audit import column_values, record_audit
from app.services.health.values import metric_read

_TABLE = HealthMetric.__tablename__


class MetricService:
    def __init__(self, factory: sessionmaker[Session]) -> None:
        self._factory = factory

    def metrics(self, *, active_only: bool = False) -> list[MetricRead]:
        """In the order they are shown, with how many days each was logged."""
        with self._factory() as session:
            repository = HealthRepository(session)
            counts = repository.value_counts()
            return [
                metric_read(metric, counts.get(metric.id, 0))
                for metric in repository.metrics(active_only=active_only)
            ]

    def metric(self, metric_id: int) -> MetricRead:
        with self._factory() as session:
            repository = HealthRepository(session)
            metric = _require(repository, metric_id)
            return metric_read(metric, repository.value_counts().get(metric_id, 0))

    def create(self, data: MetricInput) -> int:
        with session_scope(self._factory) as session:
            repository = HealthRepository(session)
            _require_free_name(repository, data.display_name)
            key = data.metric_key or _free_key(repository, data.display_name)
            if repository.metric_by_key(key) is not None:
                raise ValidationError(f"The key “{key}” is already used", field="metric_key")
            metric = HealthMetric(
                **_columns(data), metric_key=key, sort_order=repository.next_metric_position()
            )
            session.add(metric)
            session.flush()
            record_audit(
                session, AuditAction.CREATE, _TABLE, metric.id, None, column_values(metric)
            )
            return metric.id

    def update(self, metric_id: int, data: MetricInput) -> None:
        """Change a metric. What is already logged must still fit it."""
        with session_scope(self._factory) as session:
            repository = HealthRepository(session)
            metric = _require(repository, metric_id)
            _require_free_name(repository, data.display_name, metric)
            if data.metric_key not in (None, metric.metric_key):
                raise ValidationError("A metric's key cannot be changed", field="metric_key")
            if metric.is_system and (data.data_type, data.unit) != (metric.data_type, metric.unit):
                raise ValidationError("The type and unit of a built-in metric are fixed")
            self._require_fit(repository, metric, data)
            old = column_values(metric)
            for name, value in _columns(data).items():
                setattr(metric, name, value)
            session.flush()
            record_audit(session, AuditAction.UPDATE, _TABLE, metric_id, old, column_values(metric))

    def set_active(self, metric_id: int, active: bool) -> None:
        """Show or hide a metric. Hiding keeps everything that was logged."""
        with session_scope(self._factory) as session:
            metric = _require(HealthRepository(session), metric_id)
            old = column_values(metric)
            metric.is_active = active
            record_audit(session, AuditAction.UPDATE, _TABLE, metric_id, old, column_values(metric))

    def delete(self, metric_id: int, *, confirmed: bool = False) -> None:
        with session_scope(self._factory) as session:
            repository = HealthRepository(session)
            metric = _require(repository, metric_id)
            if metric.is_system:
                raise ValidationError("A built-in metric can be hidden but not deleted")
            days = repository.value_counts().get(metric_id, 0)
            goals = repository.goals_for(metric_id)
            if not confirmed:
                lost = [_count(days, "logged value")] if days else []
                lost += [_count(len(goals), "goal")] if goals else []
                extra = f" This also deletes its {' and '.join(lost)}." if lost else ""
                raise ConfirmationRequiredError(f"Delete “{metric.display_name}”?{extra}")
            for goal in goals:
                record_audit(
                    session,
                    AuditAction.DELETE,
                    goal.__tablename__,
                    goal.id,
                    column_values(goal),
                    None,
                )
                session.delete(goal)
            session.flush()
            old = column_values(metric)
            repository.delete_metric_values(metric_id)
            record_audit(session, AuditAction.DELETE, _TABLE, metric_id, old, None)
            session.delete(metric)

    @staticmethod
    def _require_fit(repository: HealthRepository, metric: HealthMetric, data: MetricInput) -> None:
        values = repository.metric_values(metric.id)
        if data.data_type is not metric.data_type:
            if values or repository.goals_for(metric.id):
                raise ValidationError("The type is fixed once something is logged or aimed for")
            return
        numbers = [row.value_number for row in values if row.value_number is not None]
        outside = sum(
            (data.min_value is not None and number < data.min_value)
            or (data.max_value is not None and number > data.max_value)
            for number in numbers
        )
        if outside:
            raise ValidationError(f"{_count(outside, 'logged value')} would be outside the limits")
        if data.options:
            lost = {row.value_text for row in values if row.value_text} - set(data.options)
            if lost:
                raise ValidationError(f"“{min(lost)}” is used in your entries, so it has to stay")


def _columns(data: MetricInput) -> dict[str, object]:
    values = data.model_dump(exclude={"metric_key"})
    values["options"] = list(data.options) or None
    return values


def _require(repository: HealthRepository, metric_id: int) -> HealthMetric:
    metric = repository.metric(metric_id)
    if metric is None:
        raise NotFoundError("That metric no longer exists")
    return metric


def _require_free_name(
    repository: HealthRepository, name: str, metric: HealthMetric | None = None
) -> None:
    other = repository.metric_named(name)
    if other is not None and other is not metric:
        raise ValidationError(
            f"There is already a metric called “{other.display_name}”", field="display_name"
        )


def _free_key(repository: HealthRepository, name: str) -> str:
    """``Caffeine (mg)`` becomes ``caffeine_mg``, with a number added if that is taken."""
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    base = re.sub(r"[^a-z0-9]+", "_", plain).strip("_")
    if not base or not base[0].isalpha():
        base = f"metric_{base}".rstrip("_")
    base = base[:45].rstrip("_")
    key, number = base, 2
    while repository.metric_by_key(key) is not None:
        key, number = f"{base}_{number}", number + 1
    return key


def _count(number: int, noun: str) -> str:
    return f"{number} {noun}{'' if number == 1 else 's'}"
