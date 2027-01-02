from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.constants import GoalPeriod, HealthGoalType, Justification, Necessity
from app.models import MonthlyBudget
from app.schemas.health import HabitInput, HealthGoalInput
from app.schemas.planning import EssentialInput, GoalInput
from app.services.finance import FinanceServices
from app.services.health import HealthServices
from app.services.overview_service import OverviewService
from tests.ledger import MARCH, Ledger, closing
from tests.wellness import TODAY, log, metric_id


@pytest.fixture
def service(finance: FinanceServices, health: HealthServices) -> OverviewService:
    return OverviewService(finance, health)


def _levels(service: OverviewService) -> dict[str, str]:
    return {i.title: i.level.value for i in service.overview(today=TODAY).insights}


def test_an_empty_database(service: OverviewService) -> None:
    data = service.overview(today=TODAY)
    assert data.summary.income_minor == data.summary.total_balance_minor == 0
    assert data.entry is None
    assert (data.habits.total, data.habits.percent) == (0, None)
    assert data.payments == data.goals == data.health_goals == []
    assert data.missing_days == ()
    assert data.days_since_finance_entry is None
    assert [i.title for i in data.insights] == ["No transactions yet", "No health entries yet"]
    assert all(link.coefficient is None for link in data.links)


def test_money_reconciles_with_the_pages_it_comes_from(
    service: OverviewService, finance: FinanceServices, ledger: Ledger
) -> None:
    ledger.open_with(50_000, ledger.sbi)
    ledger.receive(300_000)
    ledger.spend(40_000, necessity=Necessity.ESSENTIAL)
    ledger.spend(15_000, account=ledger.card, justification=Justification.UNWANTED)
    ledger.move(15_000, ledger.icici, ledger.card)
    ledger.move(20_000, ledger.icici, ledger.canara)
    ledger.spend(70_000, on=date(2026, 2, 27))

    data = service.overview(today=TODAY)
    summary = data.summary
    assert summary == finance.cashflow.dashboard(MARCH).summary
    assert (summary.income_minor, summary.expenditure_minor) == (300_000, 55_000)
    assert summary.savings_minor == summary.income_minor - summary.expenditure_minor
    assert summary.unwanted_minor == finance.waste.analyse(MARCH).confirmed_minor == 15_000
    balances = closing(finance.cashflow.balances(MARCH))
    banks = sum(balances[name] for name in ("ICICI Bank", "SBI Bank", "Canara Bank"))
    # The February spend came out before March began; the card bill is a transfer.
    assert summary.total_balance_minor == banks == 50_000 + 300_000 - 40_000 - 15_000 - 70_000
    assert data.pace.spent_minor == summary.expenditure_minor
    march = finance.comparison.year_summary(2026).months[2]
    assert march.savings_minor == summary.savings_minor


def test_reading_the_overview_closes_no_month(
    service: OverviewService, ledger: Ledger, factory: sessionmaker[Session]
) -> None:
    ledger.receive(100_000, on=date(2026, 2, 1))
    service.overview(today=TODAY)
    with factory() as session:
        assert session.scalar(select(func.count(MonthlyBudget.id))) == 0


def test_pending_payments_cover_the_rest_of_the_month(
    service: OverviewService, finance: FinanceServices, ledger: Ledger
) -> None:
    for name, amount, day in (("Rent", 10_000, 5), ("Power", 2_000, 31), ("Phone", 500, 10)):
        finance.essentials.create(
            EssentialInput(
                name=name, expected_amount_minor=amount, start_date=MARCH.start, due_day=day
            )
        )
    phone = next(r for r in finance.essentials.month(MARCH.start).rows if r.name == "Phone")
    finance.essentials.pay(
        phone.id, amount_minor=500, paid_on=date(2026, 3, 10), account_id=ledger.icici
    )
    data = service.overview(today=TODAY)
    assert [(p.name, p.is_overdue) for p in data.payments] == [("Rent", True), ("Power", False)]
    month = finance.essentials.month(MARCH.start, today=TODAY)
    assert data.payments_minor == month.remaining_minor == 12_000
    assert data.insights[0].title == "1 payment overdue"
    # The strip in Finance still only looks a few days ahead.
    assert [p.name for p in finance.recurring.reminders(today=TODAY)] == ["Rent"]


def test_health_today_habits_and_missing_days(
    service: OverviewService, health: HealthServices
) -> None:
    for day in (15, 16, 19):
        log(health, day, steps=9_000)
    walk = health.habits.create(HabitInput(name="Walk", start_date=MARCH.start))
    gym = health.habits.create(
        HabitInput(name="Gym", start_date=MARCH.start, period=GoalPeriod.WEEKLY, target_count=2)
    )
    health.habits.create(HabitInput(name="Later", start_date=date(2026, 4, 1)))
    paused = health.habits.create(HabitInput(name="Paused", start_date=MARCH.start))
    health.habits.set_active(paused, False)
    health.habits.set_done(walk, TODAY, today=TODAY)
    health.habits.set_done(gym, TODAY, today=TODAY)

    data = service.overview(today=TODAY)
    assert data.entry is None
    assert data.missing_days == (date(2026, 3, 18), date(2026, 3, 17))
    assert (data.habits.done, data.habits.total, data.habits.percent) == (1, 2, Decimal("50.0"))
    health.habits.set_done(gym, date(2026, 3, 17), today=TODAY)
    log(health, 20, steps=10_000)
    data = service.overview(today=TODAY)
    assert data.entry is not None and data.entry.values == {"steps": 10_000}
    assert data.habits.percent == Decimal("100.0")
    assert "2 days without a health entry" in _levels(service)


def test_goals_are_the_open_ones_nearest_first(
    service: OverviewService, finance: FinanceServices, health: HealthServices
) -> None:
    for name, target, saved in (
        ("Far", date(2026, 12, 1), 0),
        ("Near", date(2026, 4, 1), 0),
        ("Full", date(2026, 4, 1), 1_000),
    ):
        finance.savings.create(
            GoalInput(
                name=name,
                target_amount_minor=1_000,
                initial_amount_minor=saved,
                start_date=MARCH.start,
                target_date=target,
            )
        )
    health.goals.create(
        HealthGoalInput(
            metric_id=metric_id(health, "steps"),
            name="Walk more",
            goal_type=HealthGoalType.MINIMUM,
            target_min=8_000,
            start_date=MARCH.start,
        )
    )
    data = service.overview(today=TODAY)
    assert [goal.name for goal in data.goals] == ["Near", "Far"]
    assert [goal.name for goal in data.health_goals] == ["Walk more"]
    assert _levels(service)["“Full” is fully funded"] == "positive"


def test_outside_food_beside_meal_regularity(
    service: OverviewService, health: HealthServices, ledger: Ledger
) -> None:
    dining = ledger.category("Dining Out")
    for day in range(1, 11):
        # Ratings fall on the days with outside food. Day 1 has neither.
        if day % 2 == 0:
            ledger.spend(day * 1_000, on=date(2026, 3, day), category_id=dining)
        if day > 1:
            log(health, day, meal_regularity=2 if day % 2 == 0 else 5)
    log(health, 20, month=2, meal_regularity=1)  # Before the first transaction.
    link = service.links(today=TODAY)[0]
    assert link.title == "Outside food and meal regularity"
    assert link.days == 9
    assert link.coefficient is not None and link.coefficient < Decimal("-0.7")
    assert link.strength.startswith("Strong")


def test_links_need_enough_days(
    service: OverviewService, health: HealthServices, ledger: Ledger
) -> None:
    ledger.spend(1_000, on=TODAY - timedelta(days=3))
    log(health, 18, mood=3)
    link = service.links(today=TODAY)[2]
    assert (link.coefficient, link.strength) == (None, "Needs 7 days with both, has 1")
