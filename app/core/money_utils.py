"""Exact currency handling in integer paise. Floats are rejected, never converted."""

from __future__ import annotations

import re
from collections.abc import Sequence
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from app.core.constants import (
    CURRENCY_SYMBOL,
    FULL_ALLOCATION_BP,
    MAX_AMOUNT_MINOR,
    MINOR_PER_MAJOR,
    NOT_AVAILABLE,
)
from app.core.exceptions import MoneyError

_PAISA = Decimal("0.01")
# Plain digits, or comma groups in Indian (1,00,000) or Western (100,000) style.
_AMOUNT = re.compile(r"[+-]?(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{2,3})*,[0-9]{3})?(?:\.[0-9]*)?")


def _parse(text: str) -> Decimal:
    cleaned = re.sub(r"\s", "", text).replace(CURRENCY_SYMBOL, "", 1)
    if not _AMOUNT.fullmatch(cleaned):
        raise MoneyError(f"Not a valid amount: {text!r}")
    try:
        return Decimal(cleaned.replace(",", ""))
    except InvalidOperation as exc:
        raise MoneyError(f"Not a valid amount: {text!r}") from exc


def to_minor(value: Decimal | int | str, *, rounding: str | None = None) -> int:
    """Convert rupees to integer paise: ``to_minor("299.50") == 29950``.

    Fractions of a paisa raise ``MoneyError`` unless a ``decimal`` rounding mode such as
    ``ROUND_HALF_UP`` is given, so precision is never lost without the caller asking.
    """
    if isinstance(value, bool) or not isinstance(value, (Decimal, int, str)):
        raise MoneyError(f"Amounts must be Decimal, int or str, not {type(value).__name__}")
    amount = _parse(value) if isinstance(value, str) else Decimal(value)
    if not amount.is_finite():
        raise MoneyError("Amount must be a finite number")
    if abs(amount) > Decimal(MAX_AMOUNT_MINOR) / MINOR_PER_MAJOR:
        raise MoneyError("Amount is too large")
    rounded = amount.quantize(_PAISA, rounding=rounding)
    if rounding is None and rounded != amount:
        raise MoneyError("Amount has more than two decimal places")
    return int(rounded.scaleb(2))


def _require_minor(amount_minor: int) -> None:
    if isinstance(amount_minor, bool) or not isinstance(amount_minor, int):
        raise MoneyError(f"Paise must be an int, not {type(amount_minor).__name__}")


def from_minor(amount_minor: int) -> Decimal:
    """Convert paise to an exact rupee ``Decimal`` with two decimal places."""
    _require_minor(amount_minor)
    sign = "-" if amount_minor < 0 else ""
    rupees, paise = divmod(abs(amount_minor), MINOR_PER_MAJOR)
    return Decimal(f"{sign}{rupees}.{paise:02d}")


def group_indian(digits: str) -> str:
    head, tail = digits[:-3], digits[-3:]
    groups = [tail]
    while head:
        groups.append(head[-2:])
        head = head[:-2]
    return ",".join(reversed(groups))


def format_inr(amount_minor: int | None, *, parentheses: bool = False) -> str:
    """Format paise for display with Indian grouping, e.g. ``₹ 1,25,000.00``.

    ``None`` becomes ``N/A``. Negative amounts use a leading minus, or accounting-style
    brackets when ``parentheses`` is true.
    """
    if amount_minor is None:
        return NOT_AVAILABLE
    _require_minor(amount_minor)
    rupees, paise = divmod(abs(amount_minor), MINOR_PER_MAJOR)
    text = f"{CURRENCY_SYMBOL} {group_indian(str(rupees))}.{paise:02d}"
    if amount_minor >= 0:
        return text
    return f"({text})" if parentheses else f"-{text}"


def percent_of(part_minor: int, whole_minor: int) -> Decimal | None:
    """``part`` as a percentage of ``whole`` to one decimal, or ``None`` if whole is zero."""
    _require_minor(part_minor)
    _require_minor(whole_minor)
    if whole_minor == 0:
        return None
    return (Decimal(part_minor) * 100 / Decimal(whole_minor)).quantize(
        Decimal("0.1"), rounding=ROUND_HALF_UP
    )


def percent_change(current: Decimal | int, previous: Decimal | int) -> Decimal | None:
    """``(current - previous) / previous * 100`` to one decimal, or ``None`` if previous is 0."""
    if previous == 0:
        return None
    return ((Decimal(current) - Decimal(previous)) * 100 / Decimal(previous)).quantize(
        Decimal("0.1"), rounding=ROUND_HALF_UP
    )


def divide_minor(amount_minor: int, parts: int) -> int | None:
    """An equal share to the nearest paisa, halves away from zero. ``None`` for no parts."""
    _require_minor(amount_minor)
    if parts == 0:
        return None
    return int((Decimal(amount_minor) / parts).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def ratio_of(part_minor: int, whole_minor: int) -> Decimal | None:
    """``part / whole`` to two decimals, or ``None`` if whole is zero."""
    _require_minor(part_minor)
    _require_minor(whole_minor)
    if whole_minor == 0:
        return None
    return (Decimal(part_minor) / Decimal(whole_minor)).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )


def split_by_bp(total_minor: int, shares_bp: Sequence[int]) -> list[int]:
    """Split an amount by basis points without losing a paisa to rounding.

    Leftover paise go to the shares that lost the largest fraction, so full shares always
    add up to ``total_minor`` exactly.
    """
    _require_minor(total_minor)
    exact = [total_minor * share for share in shares_bp]
    parts = [value // FULL_ALLOCATION_BP for value in exact]
    spare = sum(exact) // FULL_ALLOCATION_BP - sum(parts)
    by_loss = sorted(range(len(exact)), key=lambda i: -(exact[i] % FULL_ALLOCATION_BP))
    for index in by_loss[:spare]:
        parts[index] += 1
    return parts


def format_percent(value: Decimal | None) -> str:
    return NOT_AVAILABLE if value is None else f"{value}%"


def format_compact(amount_minor: int) -> str:
    """A short label for chart axes: ``₹ 950``, ``₹ 12.5K``, ``₹ 3L``, ``₹ 1.2Cr``."""
    _require_minor(amount_minor)
    rupees = Decimal(amount_minor) / MINOR_PER_MAJOR
    for size, suffix in ((10_000_000, "Cr"), (100_000, "L"), (1_000, "K")):
        if abs(rupees) >= size:
            text = f"{rupees / size:.2f}".rstrip("0").rstrip(".")
            return f"{CURRENCY_SYMBOL} {text}{suffix}"
    return f"{CURRENCY_SYMBOL} {rupees.normalize():f}"
