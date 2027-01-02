from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from app.core.constants import Justification, Necessity, SystemCategory
from app.core.date_utils import DateRange, month_range, quarter_range
from app.core.exceptions import MoneyError
from app.core.money_utils import divide_minor, percent_change
from app.schemas.comparison import Figure
from app.services.finance import FinanceServices
from app.services.finance.comparison_service import project_month_end
from tests.ledger import APRIL, MARCH, Ledger

MAY_10 = date(2026, 5, 10)


# --- Percentage change ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("current", "previous", "expected"),
    [
        (150, 100, "50.0"),
        (50, 100, "-50.0"),
        (100, 100, "0.0"),
        (0, 100, "-100.0"),
        (100, 300, "-66.7"),
        (100_050, 100_000, "0.1"),  # Halves round away from zero.
        (Decimal("7.5"), Decimal("7.2"), "4.2"),
    ],
)
def test_percent_change(current: int, previous: int, expected: str) -> None:
    assert percent_change(current, previous) == Decimal(expected)


@pytest.mark.parametrize("current", [0, 1, -500, 10**14])
def test_percent_change_from_zero_is_none(current: int) -> None:
    assert percent_change(current, 0) is None
    assert percent_change(Decimal(current), Decimal("0.00")) is None


def test_divide_minor() -> None:
    assert divide_minor(5, 2) == 3
    assert divide_minor(-5, 2) == -3
    assert divide_minor(100, 3) == 33
    assert divide_minor(100, 0) is None
    with pytest.raises(MoneyError):
        divide_minor(1.5, 2)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("day", "start", "end"),
    [
        (date(2026, 1, 1), date(2026, 1, 1), date(2026, 3, 31)),
        (date(2026, 5, 31), date(2026, 4, 1), date(2026, 6, 30)),
        (date(2026, 12, 31), date(2026, 10, 1), date(2026, 12, 31)),
    ],
)
def test_quarter_range(day: date, start: date, end: date) -> None:
    assert quarter_range(day) == DateRange(start, end)


# --- Comparing periods ----------------------------------------------------------------


def test_month_over_month(finance: FinanceServices, ledger: Ledger) -> None:
    ledger.receive(100_000)
    ledger.spend(40_000, necessity=Necessity.ESSENTIAL, category_id=ledger.category("Groceries"))
    ledger.receive(100_000, on=APRIL.start)
    ledger.receive(9_000, SystemCategory.REFUND, on=APRIL.start)
    ledger.spend(
        50_000,
        on=APRIL.end,
        necessity=Necessity.NON_ESSENTIAL,
        justification=Justification.UNWANTED,
        category_id=ledger.category("Shopping"),
    )
    ledger.move(5_000, ledger.icici, ledger.sbi, on=APRIL.start)

    result = finance.comparison.month_over_month(date(2026, 4, 17), today=MAY_10)
    shown = {
        change.name: (change.current_minor, change.previous_minor, change.change_percent)
        for change in result.figures
    }
    assert shown == {
        "income": (100_000, 100_000, Decimal("0.0")),
        "expenditure": (50_000, 40_000, Decimal("25.0")),
        "savings": (50_000, 60_000, Decimal("-16.7")),
        "essential": (0, 40_000, Decimal("-100.0")),
        "non_essential": (50_000, 0, None),
        "unwanted": (50_000, 0, None),
    }
    assert result.figure(Figure.INCOME).is_better is None
    assert result.figure(Figure.EXPENDITURE).is_better is False
    assert result.figure(Figure.SAVINGS).is_better is False
    assert result.figure(Figure.ESSENTIAL).is_better is None
    assert [(c.name, c.change_minor, c.change_percent) for c in result.categories] == [
        ("Shopping", 50_000, None),
        ("Groceries", -40_000, Decimal("-100.0")),
    ]
    assert not result.is_under_way
    # The same figures as the dashboard.
    summary = finance.cashflow.summary(APRIL)
    assert result.figure(Figure.SAVINGS).current_minor == summary.savings_minor


def test_nothing_recorded_compares_as_not_available(finance: FinanceServices) -> None:
    service = finance.comparison
    for result in (
        service.month_over_month(MARCH.start, today=MAY_10),
        service.month_vs_average(MARCH.start, today=MAY_10),
        service.year_over_year(MARCH.start, today=MAY_10),
        service.quarters(MARCH.start, today=MAY_10),
    ):
        assert all(c.change_percent is None and c.is_better is None for c in result.figures)
        assert result.categories == []


def test_a_change_from_a_deficit_has_no_percentage(
    finance: FinanceServices, ledger: Ledger
) -> None:
    ledger.spend(10_000)
    ledger.receive(5_000, on=APRIL.start)
    savings = finance.comparison.month_over_month(APRIL.start).figure(Figure.SAVINGS)
    assert (savings.previous_minor, savings.current_minor) == (-10_000, 5_000)
    assert (savings.change_minor, savings.change_percent) == (15_000, None)
    assert savings.is_better is True


def test_any_two_months_and_year_over_year(finance: FinanceServices, ledger: Ledger) -> None:
    ledger.spend(20_000, on=date(2024, 2, 29))
    ledger.spend(10_000, on=date(2025, 2, 28))
    service = finance.comparison
    yearly = service.year_over_year(date(2025, 2, 1))
    assert (yearly.previous_start, yearly.previous_end) == (date(2024, 2, 1), date(2024, 2, 29))
    assert yearly.figure(Figure.EXPENDITURE).change_percent == Decimal("-50.0")
    chosen = service.months(date(2024, 2, 5), date(2025, 2, 5))
    assert chosen.figure(Figure.EXPENDITURE).change_percent == Decimal("100.0")


def test_quarters(finance: FinanceServices, ledger: Ledger) -> None:
    ledger.spend(10_000, on=date(2025, 10, 1))
    ledger.spend(20_000, on=date(2025, 12, 31))
    ledger.spend(60_000, on=date(2026, 2, 1))
    result = finance.comparison.quarters(date(2026, 3, 9))
    assert (result.previous_start, result.previous_end) == (date(2025, 10, 1), date(2025, 12, 31))
    assert result.figure(Figure.EXPENDITURE).change_percent == Decimal("100.0")
    same = finance.comparison.quarters(date(2026, 3, 9), date(2026, 1, 1))
    assert same.figure(Figure.EXPENDITURE).change_percent == Decimal("0.0")


def test_three_month_average(finance: FinanceServices, ledger: Ledger) -> None:
    ledger.spend(10_000, on=date(2025, 12, 31))
    ledger.spend(20_000, on=date(2026, 2, 28))
    ledger.receive(10_000, on=date(2026, 1, 1))
    ledger.spend(20_000, on=MARCH.start)
    ledger.spend(99_999, on=date(2025, 11, 30))  # Too early to count.
    result = finance.comparison.month_vs_average(MARCH.end, today=MAY_10)
    spent = result.figure(Figure.EXPENDITURE)
    # January had no spending and still counts.
    assert result.averaged_months == 3
    assert (spent.previous_minor, spent.change_percent) == (10_000, Decimal("100.0"))
    earned, saved = result.figure(Figure.INCOME), result.figure(Figure.SAVINGS)
    assert earned.previous_minor == 3_333
    assert saved.previous_minor == earned.previous_minor - spent.previous_minor


def test_average_leaves_out_months_before_the_first_entry(
    finance: FinanceServices, ledger: Ledger
) -> None:
    ledger.spend(30_000, on=date(2026, 2, 27))
    result = finance.comparison.month_vs_average(MARCH.start, today=MAY_10)
    assert result.averaged_months == 1
    assert result.figure(Figure.EXPENDITURE).previous_minor == 30_000


def test_a_month_under_way_says_so(finance: FinanceServices) -> None:
    result = finance.comparison.month_over_month(MAY_10, today=MAY_10)
    assert (result.days_elapsed, result.days_total, result.is_under_way) == (10, 31, True)
    future = finance.comparison.month_over_month(date(2026, 6, 1), today=MAY_10)
    assert future.days_elapsed == 0


def test_year_summary(finance: FinanceServices, ledger: Ledger) -> None:
    ledger.receive(100_000)
    ledger.spend(30_000)
    ledger.spend(20_000, on=APRIL.end)
    ledger.receive(7_000, on=date(2025, 12, 31))
    summary = finance.comparison.year_summary(2026)
    assert [row.month.month for row in summary.months if row.month] == list(range(1, 13))
    march, april = summary.months[2], summary.months[3]
    assert (march.expenditure_minor, march.savings_minor, march.income_minor) == (
        30_000,
        70_000,
        100_000,
    )
    assert april.savings_minor == -20_000
    total = summary.total
    assert (total.expenditure_minor, total.savings_minor, total.income_minor) == (
        50_000,
        50_000,
        100_000,
    )
    year = finance.cashflow.summary(DateRange(date(2026, 1, 1), date(2026, 12, 31)))
    assert total.savings_minor == year.savings_minor


# --- When money is spent --------------------------------------------------------------


def test_daily_and_weekday_pattern(finance: FinanceServices, ledger: Ledger) -> None:
    # March 2026 starts on a Sunday and the 9th is its second Monday.
    ledger.spend(30_000, on=date(2026, 3, 2))
    ledger.spend(1_000, on=date(2026, 3, 3), account=ledger.card)
    ledger.spend(500, on=date(2026, 3, 3))
    ledger.spend(80_000, on=date(2026, 3, 30))  # Dated ahead.
    ledger.move(5_000, ledger.icici, ledger.sbi, on=date(2026, 3, 4))
    pattern = finance.comparison.pattern(MARCH, today=date(2026, 3, 9))
    amounts = {d.day.day: d.amount_minor for d in pattern.days if d.amount_minor}
    assert amounts == {2: 30_000, 3: 1_500, 30: 80_000}
    assert len(pattern.days) == 31
    assert [d.day.day for d in pattern.days if d.is_future][0] == 10
    monday, tuesday = pattern.weekdays[:2]
    assert (monday.days, monday.total_minor, monday.average_minor) == (2, 30_000, 15_000)
    assert (tuesday.days, tuesday.average_minor) == (1, 1_500)


def test_weekdays_that_have_not_come_yet_have_no_average(finance: FinanceServices) -> None:
    pattern = finance.comparison.pattern(MARCH, today=MARCH.start)
    assert [d.average_minor for d in pattern.weekdays] == [None] * 6 + [0]
    assert pattern.highest_minor == 0


# --- Month to date and the projection -------------------------------------------------


def test_projection_formula() -> None:
    assert project_month_end(10_000, 1, 31) == 310_000
    assert project_month_end(10_000, 31, 31) == 10_000
    assert project_month_end(100, 3, 31) == 1_033
    assert project_month_end(0, 1, 28) == 0
    assert project_month_end(0, 0, 31) is None


def test_projection_on_the_first_day(finance: FinanceServices, ledger: Ledger) -> None:
    ledger.spend(1_000, on=date(2026, 3, 1))
    ledger.spend(2_000, on=date(2026, 3, 31))
    ledger.spend(1_500, on=APRIL.start)
    ledger.spend(9_000, on=date(2026, 4, 2))  # Dated ahead, so not spent yet.
    pace = finance.comparison.month_to_date(today=APRIL.start)
    assert (pace.days_elapsed, pace.days_in_month) == (1, 30)
    assert (pace.spent_minor, pace.daily_average_minor, pace.projected_minor) == (
        1_500,
        1_500,
        45_000,
    )
    assert (pace.previous_spent_minor, pace.previous_days) == (1_000, 1)
    assert pace.change_percent == Decimal("50.0")


def test_first_day_without_spending(finance: FinanceServices) -> None:
    pace = finance.comparison.month_to_date(today=APRIL.start)
    assert (pace.spent_minor, pace.projected_minor, pace.change_percent) == (0, 0, None)


def test_projection_ends_at_what_was_spent(finance: FinanceServices, ledger: Ledger) -> None:
    ledger.spend(12_345)
    last_day = finance.comparison.month_to_date(today=MARCH.end)
    assert last_day.projected_minor == 12_345
    # February is shorter, so all of it is compared.
    assert last_day.previous_days == 28
    over = finance.comparison.month_to_date(today=MAY_10, month=MARCH.start)
    assert (over.days_elapsed, over.projected_minor) == (31, 12_345)


def test_a_month_to_come_has_no_projection(finance: FinanceServices, ledger: Ledger) -> None:
    ledger.spend(5_000, on=date(2026, 6, 3))
    pace = finance.comparison.month_to_date(today=MAY_10, month=date(2026, 6, 1))
    assert (pace.days_elapsed, pace.spent_minor) == (0, 0)
    assert pace.projected_minor is pace.daily_average_minor is pace.change_percent is None


def test_leap_february(finance: FinanceServices, ledger: Ledger) -> None:
    ledger.spend(2_900, on=date(2028, 2, 1))
    pace = finance.comparison.month_to_date(today=date(2028, 2, 29))
    assert pace.days_in_month == month_range(date(2028, 2, 1)).days == 29
    assert pace.projected_minor == 2_900


def test_an_average_of_no_months_is_not_zero(finance: FinanceServices, ledger: Ledger) -> None:
    ledger.spend(30_000, on=MARCH.start, category_id=ledger.category("Groceries"))
    result = finance.comparison.month_vs_average(MARCH.start, today=MAY_10)
    assert result.averaged_months == 0
    for change in (*result.figures, *result.categories):
        assert (change.previous_minor, change.change_minor) == (None, None)
        assert (change.change_percent, change.is_better) == (None, None)
    assert result.figure(Figure.EXPENDITURE).current_minor == 30_000
    assert [c.name for c in result.categories] == ["Groceries"]
