"""When repeating commitments fall due, and whether a month's payments cover them."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, timedelta

from app.core.constants import DueState, Frequency, TransactionStatus
from app.core.date_utils import DateRange, days_in_month, month_range
from app.models import FinanceTransaction
from app.schemas.planning import DueStanding

_MONTHS_APART = {
    Frequency.MONTHLY: 1,
    Frequency.QUARTERLY: 3,
    Frequency.HALF_YEARLY: 6,
    Frequency.YEARLY: 12,
}
_TIMES_A_YEAR = {
    Frequency.DAILY: 365,
    Frequency.WEEKLY: 52,
    Frequency.MONTHLY: 12,
    Frequency.QUARTERLY: 4,
    Frequency.HALF_YEARLY: 2,
    Frequency.YEARLY: 1,
}


def due_dates(
    month: date, frequency: Frequency, start: date, *, end: date | None, due_day: int | None
) -> list[date]:
    """Every due date in the calendar month containing ``month``.

    A due day past the end of a short month means its last day. Without a due day, a
    commitment is due by the end of the month.
    """
    period = month_range(month)
    last = min(period.end, end) if end else period.end
    if frequency is Frequency.ONCE:
        dates = [start]
    elif frequency in (Frequency.DAILY, Frequency.WEEKLY):
        step = 1 if frequency is Frequency.DAILY else 7
        waited = max(0, (period.start - start).days)
        first = start + timedelta(days=-(-waited // step) * step)
        dates = [
            first + timedelta(days=offset) for offset in range(0, days_in_month(month) + 1, step)
        ]
    else:
        gap = (month.year - start.year) * 12 + month.month - start.month
        if gap < 0 or gap % _MONTHS_APART[frequency]:
            return []
        if due_day is None:
            # No fixed day, so an end date part-way through the month is the deadline.
            return [last] if last >= max(start, period.start) else []
        dates = [month.replace(day=min(due_day, days_in_month(month)))]
    return [day for day in dates if max(start, period.start) <= day <= last]


def monthly_equivalent(amount_minor: int, frequency: Frequency) -> int:
    """What a commitment costs in an average month, to the nearest paisa."""
    times = _TIMES_A_YEAR.get(frequency, 0)
    return (amount_minor * times + 6) // 12


def standing(
    dates: Sequence[date],
    amount_minor: int,
    payments: Sequence[FinanceTransaction],
    today: date,
) -> DueStanding:
    """Compare what fell due with what was paid or skipped in the same month."""
    paid = [row for row in payments if row.status is TransactionStatus.COMPLETED]
    skipped = [row for row in payments if row.status is TransactionStatus.SKIPPED]
    settled = len(paid) + len(skipped)
    paid_minor = sum(row.amount_minor for row in paid)
    expected = amount_minor * max(0, len(dates) - len(skipped))
    next_due = dates[settled] if settled < len(dates) else None

    if next_due is not None and paid and 0 < expected <= paid_minor:
        next_due = None  # Several instalments paid in one go.
    if next_due is None:
        if paid:
            state = DueState.PAID
        else:
            state = DueState.SKIPPED if skipped else DueState.NOT_DUE
    elif next_due < today:
        state = DueState.OVERDUE
    else:
        state = DueState.PARTLY_PAID if paid else DueState.DUE
    return DueStanding(
        state=state,
        times_due=len(dates),
        times_settled=min(settled, len(dates)),
        due_on=next_due,
        expected_minor=expected,
        paid_minor=paid_minor,
        remaining_minor=max(0, expected - paid_minor) if next_due is not None else 0,
        transaction_ids=tuple(row.id for row in payments),
    )


def payment_day(due_on: date | None, month: DateRange, today: date) -> date:
    """A sensible date for a payment made while looking at ``month``."""
    return today if today in month else due_on or month.end
