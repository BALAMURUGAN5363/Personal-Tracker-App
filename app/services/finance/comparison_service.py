"""Compares periods, sums up years, and looks at when money is spent.

The figures are the dashboard's: income is earned money only, and expenditure counts card
purchases on the day they are made.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta

from sqlalchemy.orm import Session, sessionmaker

from app.core.constants import Justification, Necessity
from app.core.date_utils import (
    DateRange,
    add_months,
    days_in_month,
    elapsed_days,
    month_range,
    quarter_range,
    year_earlier,
)
from app.core.money_utils import divide_minor, percent_change
from app.repositories.finance_repository import FinanceRepository
from app.schemas.comparison import (
    Change,
    DaySpending,
    Figure,
    MonthToDate,
    PeriodComparison,
    SpendingPattern,
    WeekdaySpending,
    YearRow,
    YearSummary,
)
from app.services.finance.expense_service import classification_totals

AVERAGE_MONTHS = 3
_UNCATEGORISED = "No category"
# For these a rise is good. For the rest it is not.
_HIGHER_IS_BETTER = frozenset({Figure.INCOME, Figure.SAVINGS})


@dataclass(slots=True)
class _Totals:
    figures: dict[Figure, int] = field(default_factory=dict)
    categories: dict[str, int] = field(default_factory=dict)


def project_month_end(spent_minor: int, days_elapsed: int, month_days: int) -> int | None:
    """``spent / days elapsed * days in month``, or ``None`` before the first day."""
    return divide_minor(spent_minor * month_days, days_elapsed)


class ComparisonService:
    def __init__(self, factory: sessionmaker[Session]) -> None:
        self._factory = factory

    # --- Two periods ------------------------------------------------------------------

    def compare(
        self, current: DateRange, previous: DateRange, *, today: date | None = None
    ) -> PeriodComparison:
        """Any period against any other, both in full."""
        with self._factory() as session:
            repo = FinanceRepository(session)
            now, then = _totals(repo, current), _totals(repo, previous)
        return _comparison(current, previous, now, then, today)

    def month_over_month(self, month: date, *, today: date | None = None) -> PeriodComparison:
        return self.months(month, add_months(month.replace(day=1), -1), today=today)

    def months(self, month: date, other: date, *, today: date | None = None) -> PeriodComparison:
        return self.compare(month_range(month), month_range(other), today=today)

    def year_over_year(self, month: date, *, today: date | None = None) -> PeriodComparison:
        period = month_range(month)
        return self.compare(period, year_earlier(period), today=today)

    def quarters(
        self, quarter: date, other: date | None = None, *, today: date | None = None
    ) -> PeriodComparison:
        """Two calendar quarters, by any day in them. The one before unless given."""
        current = quarter_range(quarter)
        previous = quarter_range(other or add_months(current.start, -3))
        return self.compare(current, previous, today=today)

    def month_vs_average(self, month: date, *, today: date | None = None) -> PeriodComparison:
        """A month against the average of the three before it.

        Months before the first entry ever are left out instead of counting as zero.
        """
        current = month_range(month)
        span = DateRange(
            add_months(current.start, -AVERAGE_MONTHS), current.start - timedelta(days=1)
        )
        with self._factory() as session:
            repo = FinanceRepository(session)
            tracked = repo.entry_span(span.end)
            counted = 0
            if tracked is not None:
                counted = sum(
                    month_range(add_months(current.start, -back)).end >= tracked.start
                    for back in range(1, AVERAGE_MONTHS + 1)
                )
            now, then = _totals(repo, current), _totals(repo, span)
        if not counted:
            return _comparison(current, span, now, None, today, averaged=0)
        average = _Totals(
            {name: divide_minor(total, counted) or 0 for name, total in then.figures.items()},
            {name: divide_minor(total, counted) or 0 for name, total in then.categories.items()},
        )
        # From the rounded averages, so that the three figures on screen add up.
        average.figures[Figure.SAVINGS] = (
            average.figures[Figure.INCOME] - average.figures[Figure.EXPENDITURE]
        )
        return _comparison(current, span, now, average, today, averaged=counted)

    # --- A year -----------------------------------------------------------------------

    def year_summary(self, year: int) -> YearSummary:
        """Expenses, savings and income for twelve months, as in the datasheet."""
        spent, earned = [0] * 12, [0] * 12
        with self._factory() as session:
            period = DateRange(date(year, 1, 1), date(year, 12, 31))
            for day, income, spending in FinanceRepository(session).daily_totals(period):
                earned[day.month - 1] += income
                spent[day.month - 1] += spending
        return YearSummary(
            year=year,
            months=[
                _year_row(date(year, index + 1, 1), earned[index], spent[index])
                for index in range(12)
            ],
            total=_year_row(None, sum(earned), sum(spent)),
        )

    # --- When money is spent ----------------------------------------------------------

    def pattern(self, period: DateRange, *, today: date | None = None) -> SpendingPattern:
        """Spending on each day, and the average for each day of the week.

        Averages cover every such day so far, also those without any spending.
        """
        today = today or date.today()
        with self._factory() as session:
            spent = FinanceRepository(session).daily_spending(period)
        days = [
            DaySpending(day=day, amount_minor=spent.get(day, 0), is_future=day > today)
            for day in period
        ]
        weekdays = []
        for weekday in range(7):
            passed = [d for d in days if d.day.weekday() == weekday and not d.is_future]
            total = sum(d.amount_minor for d in passed)
            weekdays.append(
                WeekdaySpending(
                    weekday=weekday,
                    days=len(passed),
                    total_minor=total,
                    average_minor=divide_minor(total, len(passed)),
                )
            )
        return SpendingPattern(
            days=days,
            weekdays=weekdays,
            highest_minor=max(d.amount_minor for d in days),
        )

    def month_to_date(self, *, today: date | None = None, month: date | None = None) -> MonthToDate:
        """Spending of ``month`` up to ``today``, and the month-end estimate at that pace.

        A month that is over is counted in full, so its estimate is what was spent. One
        that has not started has no estimate.
        """
        today = today or date.today()
        period = month_range(month or today)
        elapsed = elapsed_days(period, today)
        before = add_months(period.start, -1)
        previous_days = min(elapsed, days_in_month(before))
        with self._factory() as session:
            repo = FinanceRepository(session)
            spent = _spent_in_first(repo, period.start, elapsed)
            previous = _spent_in_first(repo, before, previous_days)
        return MonthToDate(
            month=period.start,
            days_elapsed=elapsed,
            days_in_month=period.days,
            spent_minor=spent,
            daily_average_minor=divide_minor(spent, elapsed),
            projected_minor=project_month_end(spent, elapsed, period.days),
            previous_spent_minor=previous,
            previous_days=previous_days,
            change_percent=percent_change(spent, previous),
        )


def _spent_in_first(repo: FinanceRepository, month: date, days: int) -> int:
    if days == 0:
        return 0
    return sum(repo.daily_spending(DateRange(month, month.replace(day=days))).values())


def _totals(repo: FinanceRepository, period: DateRange) -> _Totals:
    spending = classification_totals(repo, period)
    income = repo.earned_income(period)
    return _Totals(
        {
            Figure.INCOME: income,
            Figure.EXPENDITURE: spending.total_minor,
            Figure.SAVINGS: income - spending.total_minor,
            Figure.ESSENTIAL: spending.by_necessity[Necessity.ESSENTIAL],
            Figure.NON_ESSENTIAL: spending.by_necessity[Necessity.NON_ESSENTIAL],
            Figure.UNWANTED: spending.by_justification[Justification.UNWANTED],
        },
        {name or _UNCATEGORISED: amount for _id, name, amount in repo.spending_by_category(period)},
    )


def _change(name: str, now: int, then: int | None, *, higher_is_better: bool | None) -> Change:
    difference = None if then is None else now - then
    better = None
    if difference and higher_is_better is not None:
        better = (difference > 0) is higher_is_better
    return Change(
        name=name,
        current_minor=now,
        previous_minor=then,
        change_minor=difference,
        # A percentage of a deficit would point the wrong way.
        change_percent=percent_change(now, then) if then is not None and then > 0 else None,
        is_better=better,
    )


def _comparison(
    current: DateRange,
    previous: DateRange,
    now: _Totals,
    then: _Totals | None,
    today: date | None,
    *,
    averaged: int | None = None,
) -> PeriodComparison:
    """``then`` is ``None`` when there is nothing to compare with."""
    names = dict.fromkeys([*now.categories, *(then.categories if then else ())])
    categories = [
        _change(
            name,
            now.categories.get(name, 0),
            then.categories.get(name, 0) if then else None,
            higher_is_better=False,
        )
        for name in names
    ]
    categories.sort(
        key=lambda c: (
            -abs(c.current_minor if c.change_minor is None else c.change_minor),
            c.name.casefold(),
        )
    )
    return PeriodComparison(
        current_start=current.start,
        current_end=current.end,
        previous_start=previous.start,
        previous_end=previous.end,
        averaged_months=averaged,
        days_elapsed=elapsed_days(current, today),
        days_total=current.days,
        figures=[
            _change(
                figure,
                now.figures[figure],
                then.figures[figure] if then else None,
                higher_is_better=(
                    # Essentials cost what they cost.
                    None if figure is Figure.ESSENTIAL else figure in _HIGHER_IS_BETTER
                ),
            )
            for figure in Figure
        ],
        categories=categories,
    )


def _year_row(month: date | None, income: int, spent: int) -> YearRow:
    return YearRow(
        month=month, expenditure_minor=spent, savings_minor=income - spent, income_minor=income
    )
