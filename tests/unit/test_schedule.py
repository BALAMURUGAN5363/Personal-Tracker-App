from __future__ import annotations

from datetime import date

import pytest

from app.core.constants import DueState, Frequency, TransactionStatus
from app.core.money_utils import ratio_of, split_by_bp
from app.models import FinanceTransaction
from app.services.finance.schedule import due_dates, monthly_equivalent, standing

F = Frequency
JAN_1 = date(2026, 1, 1)


@pytest.mark.parametrize(
    ("frequency", "start", "due_day", "month", "expected"),
    [
        (F.MONTHLY, JAN_1, 5, 3, [5]),
        (F.MONTHLY, JAN_1, 31, 2, [28]),
        (F.MONTHLY, JAN_1, None, 2, [28]),
        (F.MONTHLY, date(2026, 3, 10), 5, 3, []),
        (F.MONTHLY, date(2026, 4, 1), 5, 3, []),
        (F.QUARTERLY, JAN_1, 5, 4, [5]),
        (F.QUARTERLY, JAN_1, 5, 3, []),
        (F.HALF_YEARLY, JAN_1, 5, 7, [5]),
        (F.YEARLY, date(2025, 3, 1), 9, 3, [9]),
        (F.YEARLY, date(2025, 3, 1), 9, 4, []),
        (F.WEEKLY, date(2026, 2, 26), None, 3, [5, 12, 19, 26]),
        (F.WEEKLY, date(2026, 3, 1), None, 3, [1, 8, 15, 22, 29]),
        (F.ONCE, date(2026, 3, 9), None, 3, [9]),
        (F.ONCE, date(2026, 3, 9), None, 4, []),
    ],
)
def test_due_dates(
    frequency: Frequency, start: date, due_day: int | None, month: int, expected: list[int]
) -> None:
    found = due_dates(date(2026, month, 1), frequency, start, end=None, due_day=due_day)
    assert found == [date(2026, month, day) for day in expected]


def test_daily_and_end_dates() -> None:
    march = date(2026, 3, 1)
    assert len(due_dates(march, F.DAILY, JAN_1, end=None, due_day=None)) == 31
    ends = date(2026, 3, 4)
    assert len(due_dates(march, F.DAILY, JAN_1, end=ends, due_day=None)) == 4
    assert due_dates(march, F.MONTHLY, JAN_1, end=ends, due_day=5) == []
    assert due_dates(march, F.MONTHLY, JAN_1, end=date(2026, 2, 28), due_day=None) == []


@pytest.mark.parametrize(
    ("frequency", "expected"),
    [
        (F.MONTHLY, 1_200),
        (F.QUARTERLY, 400),
        (F.HALF_YEARLY, 200),
        (F.YEARLY, 100),
        (F.WEEKLY, 5_200),
        (F.DAILY, 36_500),
        (F.ONCE, 0),
    ],
)
def test_monthly_equivalent(frequency: Frequency, expected: int) -> None:
    assert monthly_equivalent(1_200, frequency) == expected


def _payment(amount: int) -> FinanceTransaction:
    status = TransactionStatus.COMPLETED if amount else TransactionStatus.SKIPPED
    return FinanceTransaction(id=1, amount_minor=amount, status=status)


@pytest.mark.parametrize(
    ("days", "payments", "state", "remaining"),
    [
        ([20], [], DueState.DUE, 500),
        ([15], [], DueState.DUE, 500),
        ([14], [], DueState.OVERDUE, 500),
        ([14], [480], DueState.PAID, 0),  # A smaller bill than expected is still paid.
        ([14], [0], DueState.SKIPPED, 0),
        ([], [], DueState.NOT_DUE, 0),
        ([], [500], DueState.PAID, 0),
        ([5, 20], [500], DueState.PARTLY_PAID, 500),
        ([5, 12, 20], [500], DueState.OVERDUE, 1_000),
        ([5, 12, 20], [1_500], DueState.PAID, 0),
    ],
)
def test_standing(days: list[int], payments: list[int], state: DueState, remaining: int) -> None:
    dates = [date(2026, 3, day) for day in days]
    found = standing(dates, 500, [_payment(p) for p in payments], date(2026, 3, 15))
    assert (found.state, found.remaining_minor) == (state, remaining)


def test_a_commitment_that_varies_is_not_paid_by_nothing() -> None:
    found = standing([date(2026, 3, 20)], 0, [], date(2026, 3, 15))
    assert found.state is DueState.DUE


@pytest.mark.parametrize("total", [0, 1, 2, 99, 100, 3_333_333, 10**14 + 7])
@pytest.mark.parametrize("shares", [[5_000, 3_000, 2_000], [3_333, 3_333, 3_334], [1] * 10_000])
def test_a_full_split_never_loses_a_paisa(total: int, shares: list[int]) -> None:
    parts = split_by_bp(total, shares)
    assert sum(parts) == total
    assert all(
        abs(part - total * share / 10_000) < 1.5 for part, share in zip(parts, shares, strict=True)
    )


def test_ratio_is_none_over_zero() -> None:
    assert ratio_of(100, 0) is None
    assert str(ratio_of(200, 300)) == "0.67"
