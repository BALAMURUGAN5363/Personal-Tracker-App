from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from app.core.constants import (
    BudgetBucket,
    BudgetStatus,
    ChartType,
    GoalPeriod,
    InsightLevel,
    MetricDataType,
    PreferredDirection,
)
from app.core.money_utils import percent_change, percent_of
from app.schemas.comparison import MonthToDate
from app.schemas.finance import CashflowSummary
from app.schemas.health import HabitConsistency, MetricRead, Streak
from app.schemas.overview import FinanceFacts, HealthFacts, Insight, MetricWeek
from app.schemas.planning import BudgetLine, Reminder
from app.services.finance.comparison_service import project_month_end
from app.services.insight_engine import InsightEngine

INFO, GOOD = InsightLevel.INFORMATION, InsightLevel.POSITIVE
REVIEW, WARNING = InsightLevel.NEEDS_REVIEW, InsightLevel.WARNING


def _money(
    income: int = 0,
    spent: int = 0,
    *,
    unclassified: int = 0,
    day: int = 15,
    previous: int = 0,
    **extra: object,
) -> FinanceFacts:
    facts: dict[str, object] = {
        "summary": CashflowSummary(
            income_minor=income,
            expenditure_minor=spent,
            refunds_minor=0,
            essential_minor=spent - unclassified,
            non_essential_minor=0,
            unclassified_minor=unclassified,
            unwanted_minor=0,
            savings_minor=income - spent,
            savings_rate=percent_of(income - spent, income),
            essential_share=None,
            non_essential_share=None,
            unwanted_share=None,
            total_balance_minor=0,
            available_balance_minor=0,
        ),
        "pace": MonthToDate(
            month=date(2026, 3, 1),
            days_elapsed=day,
            days_in_month=31,
            spent_minor=spent,
            daily_average_minor=0,
            projected_minor=project_month_end(spent, day, 31),
            previous_spent_minor=previous,
            previous_days=day,
            change_percent=percent_change(spent, previous),
        ),
        "budget": [],
        "suspected_waste_minor": 0,
        "payments": [],
        "goals": [],
        "days_since_entry": 0,
    }
    return FinanceFacts(**(facts | extra))


def _body(**extra: object) -> HealthFacts:
    facts: dict[str, object] = {
        "weeks": [],
        "habits": [],
        "goals": [],
        "logging_streak": Streak(current=1, longest=1),
        "missing_days": (),
        "days_since_entry": 0,
    }
    return HealthFacts(**(facts | extra))


def _titles(found: list[Insight]) -> dict[str, InsightLevel]:
    return {insight.title: insight.level for insight in found}


def test_nothing_to_say() -> None:
    assert InsightEngine().run(_money(), _body()) == []


def test_spending_above_income() -> None:
    found = InsightEngine().finance(_money(1_000, 1_500, day=2))
    assert _titles(found) == {"Spending is above income": WARNING}
    assert "₹ 5.00" in found[0].detail


@pytest.mark.parametrize(("spent", "praised"), [(80_000, True), (80_200, False)])
def test_savings_on_target(spent: int, praised: bool) -> None:
    found = _titles(InsightEngine().finance(_money(100_000, spent, day=31)))
    assert ("Savings are on target" in found) is praised


def test_early_days_are_not_judged() -> None:
    # Day 1 would project 31 times what was spent.
    assert InsightEngine().finance(_money(100_000, 20_000, day=1, previous=1_000)) == []


def test_pace_against_last_month() -> None:
    engine = InsightEngine()
    more = _titles(engine.finance(_money(100_000, 12_000, previous=10_000)))
    assert more["Spending is 20.0% more than last month"] is REVIEW
    less = _titles(engine.finance(_money(100_000, 8_000, previous=10_000)))
    assert less["Spending is 20.0% less than last month"] is GOOD
    unknown = _titles(engine.finance(_money(100_000, 8_000, previous=0)))
    assert not any("last month" in title for title in unknown)


def test_projection_is_called_an_estimate() -> None:
    engine = InsightEngine()
    high = engine.finance(_money(100_000, 60_000))
    remark = next(i for i in high if i.title == "Spending may pass income by month end")
    assert remark.level is REVIEW and "estimate" in remark.detail
    low = next(i for i in engine.finance(_money(100_000, 10_000)) if i.level is INFO)
    assert low.title == "Month-end estimate" and "estimate" in low.detail


def test_budget_lines() -> None:
    def line(name: str, status: BudgetStatus | None, bucket: BudgetBucket) -> BudgetLine:
        return BudgetLine(
            name=name,
            percent_bp=5_000,
            bucket=bucket,
            category_ids=(),
            allocated_minor=100,
            actual_minor=95,
            remaining_minor=5,
            used_percent=Decimal(95),
            status=status,
        )

    budget = [
        line("Needs", BudgetStatus.OVERSPENT, BudgetBucket.NEEDS),
        line("Wants", BudgetStatus.NEAR_LIMIT, BudgetBucket.WANTS),
        line("Savings", None, BudgetBucket.SAVINGS),
    ]
    assert _titles(InsightEngine().finance(_money(budget=budget))) == {
        "“Needs” is over budget": WARNING,
        "“Wants” is close to its limit": REVIEW,
    }


def test_waste_classification_and_gaps() -> None:
    facts = _money(0, 1_000, unclassified=250, suspected_waste_minor=500, days_since_entry=3, day=2)
    assert _titles(InsightEngine().finance(facts)) == {
        "No income recorded this month": INFO,
        "₹ 5.00 may have been avoidable": REVIEW,
        "25.0% of spending is unclassified": REVIEW,
        "No transactions dated in the last 3 days": INFO,
    }


def _week(average: str | None, days: int, direction: PreferredDirection) -> MetricWeek:
    metric = MetricRead(
        id=1,
        metric_key="m",
        display_name="Metric",
        category="Test",
        data_type=MetricDataType.DECIMAL,
        unit=None,
        preferred_direction=direction,
        default_target=8,
        min_value=None,
        max_value=None,
        options=(),
        chart_type=ChartType.LINE,
        is_system=False,
        is_active=True,
    )
    return MetricWeek(metric=metric, average=average and Decimal(average), days=days)


HIGHER, LOWER = PreferredDirection.HIGHER, PreferredDirection.LOWER


@pytest.mark.parametrize(
    ("average", "days", "direction", "level"),
    [
        ("8", 3, HIGHER, GOOD),
        ("7.3", 3, HIGHER, None),  # Close enough to leave alone.
        ("7", 3, HIGHER, REVIEW),
        ("7", 2, HIGHER, None),
        (None, 0, HIGHER, None),
        ("8", 7, LOWER, GOOD),
        ("9", 7, LOWER, REVIEW),
    ],
)
def test_weekly_averages(
    average: str | None, days: int, direction: PreferredDirection, level: InsightLevel | None
) -> None:
    found = InsightEngine().health(_body(weeks=[_week(average, days, direction)]))
    assert [insight.level for insight in found] == ([level] if level else [])


def test_habits_and_logging() -> None:
    def habit(name: str, achieved: int, counted: int) -> HabitConsistency:
        return HabitConsistency(
            habit_id=1,
            name=name,
            period=GoalPeriod.DAILY,
            achieved=achieved,
            counted=counted,
            percent=Decimal(achieved * 100 / counted) if counted else None,
        )

    habits = [habit("Walk", 9, 10), habit("Read", 2, 10), habit("New", 0, 1), habit("None", 0, 0)]
    facts = _body(
        habits=habits,
        logging_streak=Streak(current=7, longest=9),
        missing_days=(date(2026, 3, 2),),
    )
    assert _titles(InsightEngine().health(facts)) == {
        "1 day without a health entry": REVIEW,
        "7 days logged in a row": GOOD,
        "“Walk” is going well": GOOD,
        "“Read” is often missed": REVIEW,
    }


def test_a_long_gap_is_a_warning() -> None:
    found = InsightEngine().health(_body(days_since_entry=5, missing_days=(date(2026, 3, 2),)))
    assert _titles(found) == {"Nothing logged for 4 days": WARNING}


def test_the_most_pressing_come_first() -> None:
    late = Reminder(name="Rent", amount_minor=1, due_on=date(2026, 3, 1), is_overdue=True)
    found = InsightEngine().run(
        _money(0, 1_000, unclassified=1_000, payments=[late]),
        _body(logging_streak=Streak(current=8, longest=8)),
    )
    levels = [insight.level for insight in found]
    assert levels[0] is WARNING
    order = [WARNING, REVIEW, GOOD, INFO]
    assert levels == sorted(levels, key=order.index)
    assert set(levels) == set(order)
