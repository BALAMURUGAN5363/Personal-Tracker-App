"""Checking, reading and averaging the values of health metrics."""

from __future__ import annotations

import math
from collections.abc import Collection
from decimal import ROUND_HALF_UP, Decimal

from app.core.constants import NUMERIC_TYPES, MetricDataType
from app.core.exceptions import ValidationError
from app.core.validators import require_in_range, require_text
from app.models import HealthMetric, HealthMetricValue
from app.schemas.health import MetricRead, MetricValue

MAX_TEXT = 1_000
_CENT = Decimal("0.01")


def clean_value(metric: HealthMetric, value: MetricValue) -> float | str:
    """What to store for ``value``, or a ``ValidationError`` naming the metric."""
    name, kind = metric.display_name, metric.data_type

    def refuse(reason: str) -> ValidationError:
        return ValidationError(f"{name} {reason}", field=metric.metric_key)

    if kind is MetricDataType.BOOLEAN:
        if not isinstance(value, bool):
            raise refuse("must be yes or no")
        return float(value)
    if kind in NUMERIC_TYPES:
        if isinstance(value, (bool, str)):
            raise refuse("must be a number")
        number = float(value)
        if not math.isfinite(number):
            raise refuse("must be a number")
        if kind is not MetricDataType.DECIMAL and not number.is_integer():
            raise refuse("must be a whole number")
        return require_in_range(
            number, field=name, minimum=_tidy(metric.min_value), maximum=_tidy(metric.max_value)
        )
    if not isinstance(value, str):
        raise refuse("must be text")
    text = require_text(value, field=name, max_length=MAX_TEXT)
    if kind is MetricDataType.CATEGORY and text not in (metric.options or []):
        raise refuse(f"has no choice called “{text}”")
    return text


def _tidy(limit: float | None) -> float | None:
    """Whole limits as integers, so that messages say 5 and not 5.0."""
    return int(limit) if limit is not None and limit.is_integer() else limit


def read_value(row: HealthMetricValue) -> bool | int | float | str:
    """A stored value in the type of its metric."""
    if row.value_number is None:
        return row.value_text or ""
    if row.metric.data_type is MetricDataType.BOOLEAN:
        return bool(row.value_number)
    if row.metric.data_type is MetricDataType.DECIMAL:
        return row.value_number
    return int(row.value_number)


def metric_read(metric: HealthMetric, days_logged: int = 0) -> MetricRead:
    return MetricRead(
        id=metric.id,
        metric_key=metric.metric_key,
        display_name=metric.display_name,
        category=metric.category,
        data_type=metric.data_type,
        unit=metric.unit,
        preferred_direction=metric.preferred_direction,
        default_target=metric.default_target,
        min_value=metric.min_value,
        max_value=metric.max_value,
        options=tuple(metric.options or ()),
        chart_type=metric.chart_type,
        is_system=metric.is_system,
        is_active=metric.is_active,
        days_logged=days_logged,
    )


def exact(value: float) -> Decimal:
    """The number as it was typed: 72.2, not 72.2000000000000028."""
    return Decimal(str(value))


def total_of(values: Collection[float]) -> Decimal:
    return sum((exact(value) for value in values), Decimal(0))


def average_of(values: Collection[float]) -> Decimal | None:
    """The mean to two decimals, or ``None`` when there is nothing to average."""
    if not values:
        return None
    return (total_of(values) / len(values)).quantize(_CENT, rounding=ROUND_HALF_UP)


def share_of(part: int, whole: int) -> Decimal | None:
    """A percentage to one decimal, or ``None`` when ``whole`` is zero."""
    if not whole:
        return None
    return (Decimal(part) * 100 / whole).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
