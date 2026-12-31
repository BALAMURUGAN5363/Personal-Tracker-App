from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal

import pytest

from app.core.constants import MAX_AMOUNT_MINOR
from app.core.exceptions import MoneyError
from app.core.money_utils import format_inr, from_minor, to_minor


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("299.50", 29_950),
        ("₹299.50", 29_950),
        ("₹ 1,25,000.00", 12_500_000),
        ("125,000", 12_500_000),
        ("2687.5", 268_750),
        (".5", 50),
        ("-12.34", -1_234),
        ("0", 0),
        (40_000, 4_000_000),
        (Decimal("0.01"), 1),
        (Decimal("1E+3"), 100_000),
    ],
)
def test_to_minor(value: Decimal | int | str, expected: int) -> None:
    result = to_minor(value)
    assert result == expected
    assert type(result) is int


@pytest.mark.parametrize("value", [299.5, 0.0, float("nan"), True, None])
def test_to_minor_rejects_non_exact_types(value: object) -> None:
    with pytest.raises(MoneyError, match="must be Decimal, int or str"):
        to_minor(value)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "value", ["", " ", ".", "-", "abc", "1.2.3", "1,2", "12,34", "1e5", "NaN", "Infinity", "₹₹5"]
)
def test_to_minor_rejects_malformed_text(value: str) -> None:
    with pytest.raises(MoneyError):
        to_minor(value)


@pytest.mark.parametrize("value", [Decimal("NaN"), Decimal("Infinity")])
def test_to_minor_rejects_non_finite_decimals(value: Decimal) -> None:
    with pytest.raises(MoneyError, match="finite"):
        to_minor(value)


def test_sub_paisa_amounts_need_explicit_rounding() -> None:
    for value in ("10.005", "1." + "0" * 40 + "1"):
        with pytest.raises(MoneyError, match="two decimal places"):
            to_minor(value)
    assert to_minor("10.005", rounding=ROUND_HALF_UP) == 1_001


def test_amounts_fit_in_a_sqlite_integer() -> None:
    assert to_minor(from_minor(MAX_AMOUNT_MINOR)) == MAX_AMOUNT_MINOR
    with pytest.raises(MoneyError, match="too large"):
        to_minor(from_minor(MAX_AMOUNT_MINOR + 1))


@pytest.mark.parametrize("minor", [0, 1, -1, 99, 100, -5, 29_950, -12_345_678])
def test_from_minor_round_trips(minor: int) -> None:
    amount = from_minor(minor)
    assert isinstance(amount, Decimal)
    assert amount.as_tuple().exponent == -2
    assert to_minor(amount) == minor


def test_many_small_amounts_add_up_exactly() -> None:
    # The float version of this sum is 99.9999999999986.
    assert sum(to_minor("0.10") for _ in range(1_000)) == to_minor("100")


@pytest.mark.parametrize(
    ("minor", "expected"),
    [
        (0, "₹ 0.00"),
        (5, "₹ 0.05"),
        (29_950, "₹ 299.50"),
        (99_999, "₹ 999.99"),
        (100_000, "₹ 1,000.00"),
        (12_500_000, "₹ 1,25,000.00"),
        (1_234_567_890, "₹ 1,23,45,678.90"),
        (-150_050, "-₹ 1,500.50"),
        (None, "N/A"),
    ],
)
def test_format_inr(minor: int | None, expected: str) -> None:
    assert format_inr(minor) == expected


def test_format_inr_with_accounting_brackets() -> None:
    assert format_inr(-150_050, parentheses=True) == "(₹ 1,500.50)"
    assert format_inr(150_050, parentheses=True) == "₹ 1,500.50"


def test_float_paise_are_rejected() -> None:
    with pytest.raises(MoneyError):
        from_minor(100.0)  # type: ignore[arg-type]
    with pytest.raises(MoneyError):
        format_inr(100.0)  # type: ignore[arg-type]
