from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from app.core.constants import MAX_ENTRY_MINOR, Necessity, TransactionStatus, TransactionType
from app.core.exceptions import MoneyError, ValidationError
from app.core.money_utils import format_percent, percent_of
from app.schemas.common import validated
from app.schemas.finance import BulkEdit, TransactionFilter, TransactionInput


def _input(**overrides: object) -> TransactionInput:
    values: dict[str, object] = {
        "transaction_date": date(2026, 3, 10),
        "transaction_type": TransactionType.EXPENSE,
        "amount_minor": 29_950,
        "title": "Test",
        "account_id": 1,
    }
    return validated(TransactionInput, **(values | overrides))


@pytest.mark.parametrize("amount", [299.5, 299.0, "29950", Decimal("29950"), True, -1])
def test_only_whole_paise_are_accepted(amount: object) -> None:
    with pytest.raises(ValidationError):
        _input(amount_minor=amount)


def test_amount_limits() -> None:
    assert _input(amount_minor=1).amount_minor == 1
    assert _input(amount_minor=MAX_ENTRY_MINOR).amount_minor == MAX_ENTRY_MINOR
    with pytest.raises(ValidationError):
        _input(amount_minor=MAX_ENTRY_MINOR + 1)


def test_zero_is_only_for_skipped_entries() -> None:
    with pytest.raises(ValidationError, match="greater than zero"):
        _input(amount_minor=0)
    assert _input(amount_minor=0, status=TransactionStatus.SKIPPED).amount_minor == 0


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"title": "   "}, "Title"),
        ({"transaction_type": TransactionType.TRANSFER}, "Choose the account"),
        ({"transaction_type": TransactionType.TRANSFER, "to_account_id": 1}, "two different"),
        ({"to_account_id": 2}, "Only transfers"),
        (
            {"transaction_type": TransactionType.INCOME, "necessity": Necessity.ESSENTIAL},
            "Only expenses",
        ),
    ],
)
def test_inconsistent_entries_are_refused(overrides: dict[str, object], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        _input(**overrides)


def test_text_is_trimmed_and_blanks_become_none() -> None:
    entry = _input(title="  Milk ", merchant="  ", notes="")
    assert (entry.title, entry.merchant, entry.notes) == ("Milk", None, None)


def test_filter_ranges_must_be_in_order() -> None:
    with pytest.raises(ValidationError, match="Minimum"):
        validated(TransactionFilter, min_amount_minor=2, max_amount_minor=1)
    with pytest.raises(ValidationError, match="Start date"):
        validated(TransactionFilter, date_from=date(2026, 2, 1), date_to=date(2026, 1, 1))


def test_bulk_edit_needs_a_change() -> None:
    with pytest.raises(ValidationError):
        validated(BulkEdit)


@pytest.mark.parametrize(
    ("part", "whole", "expected", "text"),
    [
        (1, 3, Decimal("33.3"), "33.3%"),
        (1, 2_000, Decimal("0.1"), "0.1%"),
        (-5_000, 10_000, Decimal("-50.0"), "-50.0%"),
        (0, 10_000, Decimal("0.0"), "0.0%"),
        (5_000, 0, None, "N/A"),
        (0, 0, None, "N/A"),
    ],
)
def test_percent_of(part: int, whole: int, expected: Decimal | None, text: str) -> None:
    assert percent_of(part, whole) == expected
    assert format_percent(percent_of(part, whole)) == text


def test_percent_of_refuses_floats() -> None:
    with pytest.raises(MoneyError):
        percent_of(1.5, 3)  # type: ignore[arg-type]
