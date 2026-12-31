"""Reusable input checks. Each returns the clean value or raises ``ValidationError``."""

from __future__ import annotations

from collections.abc import Iterable
from decimal import Decimal

from app.core.constants import FULL_ALLOCATION_BP, MAX_AMOUNT_MINOR
from app.core.exceptions import ValidationError


def require_text(value: str | None, *, field: str, max_length: int = 120) -> str:
    """Strip surrounding whitespace and require something to be left."""
    text = (value or "").strip()
    if not text:
        raise ValidationError(f"{field} is required", field=field)
    if len(text) > max_length:
        raise ValidationError(f"{field} must be at most {max_length} characters", field=field)
    return text


def require_amount_minor(value: int, *, field: str = "amount", allow_zero: bool = False) -> int:
    """Require a storable paise amount above zero (or zero, if allowed)."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValidationError(f"{field} must be whole paise", field=field)
    if value < 0 or (value == 0 and not allow_zero):
        raise ValidationError(f"{field} must be greater than zero", field=field)
    if value > MAX_AMOUNT_MINOR:
        raise ValidationError(f"{field} is too large", field=field)
    return value


def require_in_range[N: (int, float, Decimal)](
    value: N, *, field: str, minimum: N | None = None, maximum: N | None = None
) -> N:
    """Require ``minimum <= value <= maximum``; either bound may be omitted.

    Written so that NaN, which compares false to everything, is rejected.
    """
    if value != value:
        raise ValidationError(f"{field} must be a number", field=field)
    if minimum is not None and not value >= minimum:
        raise ValidationError(f"{field} must be at least {minimum}", field=field)
    if maximum is not None and not value <= maximum:
        raise ValidationError(f"{field} must be at most {maximum}", field=field)
    return value


def require_full_allocation(percentages_bp: Iterable[int]) -> None:
    """Require allocation percentages, in basis points, to total exactly 100%."""
    values = list(percentages_bp)
    if any(value < 0 for value in values):
        raise ValidationError("Allocation percentages cannot be negative", field="percent")
    total = sum(values)
    if total != FULL_ALLOCATION_BP:
        raise ValidationError(
            f"Allocation must total 100%, not {Decimal(total) / 100}%", field="percent"
        )
