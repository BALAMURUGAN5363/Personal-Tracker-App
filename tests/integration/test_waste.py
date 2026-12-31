from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from app.core.constants import Frequency, Justification, Necessity, WasteRule
from app.schemas.planning import CommitmentInput, WasteReport
from app.services.finance import FinanceServices
from tests.ledger import MARCH, Ledger

ESSENTIAL = Necessity.ESSENTIAL
JUSTIFIED, UNWANTED = Justification.JUSTIFIED, Justification.UNWANTED


def _rules(report: WasteReport) -> dict[int, set[WasteRule]]:
    return {item.transaction_id: {flag.rule for flag in item.flags} for item in report.items}


def _monthly(
    ledger: Ledger, title: str, amount: int, months: tuple[int, ...] = (1, 2, 3), **extra: object
) -> list[int]:
    return [
        ledger.spend(amount, on=date(2026, month, 8), title=title, **extra).id for month in months
    ]


# --- Confirmed against suspected ------------------------------------------------------


def test_nothing_recorded(finance: FinanceServices) -> None:
    report = finance.waste.analyse(MARCH)
    assert report.items == report.top == []
    assert report.confirmed_of_expenses is report.confirmed_of_income is None
    assert report.suspected_of_expenses is report.suspected_of_income is None
    assert report.projected_annual_minor == 0


def test_confirmed_and_suspected_never_overlap(finance: FinanceServices, ledger: Ledger) -> None:
    ledger.receive(1_000_000)
    ledger.spend(50_000, title="Gadget", tags=("impulse",), justification=UNWANTED)
    ledger.spend(30_000, title="Shoes", tags=("Impulse",))
    ledger.spend(20_000, title="Gift", tags=("impulse",), justification=JUSTIFIED)
    ledger.spend(100_000, title="School fees")
    report = finance.waste.analyse(MARCH)
    assert (report.confirmed_minor, report.suspected_minor) == (50_000, 30_000)
    assert report.confirmed_of_expenses == Decimal("25.0")
    assert report.confirmed_of_income == Decimal("5.0")
    assert report.suspected_of_expenses == Decimal("15.0")
    assert report.suspected_of_income == Decimal("3.0")


def test_two_rules_on_one_expense_count_it_once(finance: FinanceServices, ledger: Ledger) -> None:
    ledger.spend(5_000, title="Late fee", tags=("impulse",))
    report = finance.waste.analyse(MARCH)
    assert len(report.items[0].flags) == 2
    assert report.suspected_minor == 5_000


def test_reviewing_moves_or_clears_an_item(finance: FinanceServices, ledger: Ledger) -> None:
    first = ledger.spend(5_000, title="A", tags=("impulse",)).id
    second = ledger.spend(7_000, title="B", tags=("impulse",)).id
    finance.waste.mark_unwanted([first])
    finance.waste.mark_justified([second])
    report = finance.waste.analyse(MARCH)
    assert (report.confirmed_minor, report.suspected_minor) == (5_000, 0)
    finance.transactions.undo()
    assert finance.waste.analyse(MARCH).suspected_minor == 7_000


# --- Each rule ------------------------------------------------------------------------


def test_unused_recurring_charge(finance: FinanceServices, ledger: Ledger) -> None:
    ids = _monthly(ledger, "Streaming", 49_900)
    _monthly(ledger, "Insurance", 80_000, necessity=ESSENTIAL)
    _monthly(ledger, "Two months only", 70_000, (2, 3))
    report = finance.waste.analyse(MARCH)
    assert _rules(report) == {ids[-1]: {WasteRule.UNUSED_RECURRING}}
    assert report.avoidable_monthly_minor == 49_900
    assert report.projected_annual_minor == 49_900 * 12


def test_a_charge_once_justified_is_left_alone(finance: FinanceServices, ledger: Ledger) -> None:
    ids = _monthly(ledger, "Streaming", 49_900)
    finance.waste.mark_justified([ids[1]])
    assert finance.waste.analyse(MARCH).items == []


def test_avoidable_cost_uses_the_frequency(finance: FinanceServices, ledger: Ledger) -> None:
    entry = finance.expenses.prepare(
        account_id=ledger.icici, amount_minor=120_000, spent_on=MARCH.start, title="Yearly club"
    )
    row_id = finance.recurring.create(
        CommitmentInput(entry=entry, frequency=Frequency.YEARLY, start_date=MARCH.start)
    )
    paid = finance.recurring.pay(row_id, amount_minor=120_000, paid_on=MARCH.start)
    finance.waste.mark_unwanted([paid.id])
    report = finance.waste.analyse(MARCH)
    assert (report.confirmed_minor, report.avoidable_monthly_minor) == (120_000, 10_000)
    assert report.projected_annual_minor == 120_000
    finance.recurring.set_active(row_id, False)
    assert finance.waste.analyse(MARCH).avoidable_monthly_minor == 0


def test_repeated_small_spends(finance: FinanceServices, ledger: Ledger) -> None:
    for day in (1, 6, 11, 16):
        ledger.spend(4_000, on=date(2026, 3, day), title="Tea stall")
    assert finance.waste.analyse(MARCH).items == []
    ledger.spend(4_500, on=date(2026, 3, 21), title="tea STALL")
    report = finance.waste.analyse(MARCH)
    assert set().union(*_rules(report).values()) == {WasteRule.REPEATED_SMALL}
    assert report.suspected_minor == 20_500
    assert [(entry.count, entry.amount_minor) for entry in report.top] == [(5, 20_500)]


def test_budget_overshoot_points_at_the_latest_optional_spending(
    finance: FinanceServices, ledger: Ledger
) -> None:
    ledger.receive(1_000_000)
    place = {"envelope_id": ledger.personal}
    ledger.spend(250_000, on=date(2026, 3, 5), title="Early", **place)
    last = ledger.spend(90_000, on=date(2026, 3, 20), title="Late", **place)
    ledger.spend(20_000, on=date(2026, 3, 25), title="Medicine", necessity=ESSENTIAL, **place)
    report = finance.waste.analyse(MARCH)
    assert _rules(report) == {last.id: {WasteRule.BUDGET_OVERSHOOT}}
    assert report.suspected_minor == 60_000  # Only what is over the 3,000 rupee budget.


def test_an_essential_payment_is_not_called_an_overshoot(
    finance: FinanceServices, ledger: Ledger
) -> None:
    from tests.integration.test_essentials import _need

    ledger.receive(100_000)
    rent = ledger.spend(90_000, title="Rent", envelope_id=ledger.family)
    assert finance.waste.analyse(MARCH).suspected_minor == 40_000
    finance.essentials.link(finance.essentials.create(_need()), rent.id)
    assert finance.waste.analyse(MARCH).items == []


@pytest.mark.parametrize(("gap", "flagged"), [(0, True), (3, True), (4, False)])
def test_duplicates_within_the_window(
    finance: FinanceServices, ledger: Ledger, gap: int, flagged: bool
) -> None:
    ledger.spend(45_000, on=date(2026, 3, 10), title="Order", merchant="Shop", necessity=ESSENTIAL)
    second = ledger.spend(
        45_000, on=date(2026, 3, 10 + gap), title="Other", merchant="SHOP", necessity=ESSENTIAL
    )
    ledger.spend(45_000, on=date(2026, 3, 10), title="Order", merchant="Elsewhere")
    ledger.spend(45_001, on=date(2026, 3, 10), title="Order", merchant="Shop")
    expected = {second.id: {WasteRule.DUPLICATE}} if flagged else {}
    assert _rules(finance.waste.analyse(MARCH)) == expected


def test_a_duplicate_across_a_month_end(finance: FinanceServices, ledger: Ledger) -> None:
    ledger.spend(45_000, on=date(2026, 2, 28), title="Order")
    again = ledger.spend(45_000, on=date(2026, 3, 1), title="Order")
    assert _rules(finance.waste.analyse(MARCH)) == {again.id: {WasteRule.DUPLICATE}}


def test_spending_spike_against_three_months(finance: FinanceServices, ledger: Ledger) -> None:
    travel = {"category_id": ledger.category("Travel")}
    for month, amount in ((12, 100_000), (1, 110_000), (2, 90_000)):
        year = 2025 if month == 12 else 2026
        ledger.spend(amount, on=date(year, month, 5), title=f"Trip {month}", **travel)
    big = ledger.spend(250_000, title="Big trip", **travel)
    ledger.spend(30_000, title="Taxi", **travel)
    ledger.spend(500_000, title="New", category_id=ledger.category("Shopping"))
    report = finance.waste.analyse(MARCH)
    assert _rules(report) == {big.id: {WasteRule.SPENDING_SPIKE}}
    assert report.suspected_minor == 180_000


def test_a_modest_rise_is_not_a_spike(finance: FinanceServices, ledger: Ledger) -> None:
    travel = {"category_id": ledger.category("Travel")}
    for month, amount in ((12, 100_000), (1, 100_001), (2, 99_999), (3, 150_000)):
        year = 2025 if month == 12 else 2026
        ledger.spend(amount, on=date(year, month, 5), title=f"Trip {month}", **travel)
    assert finance.waste.analyse(MARCH).items == []


def test_fees(finance: FinanceServices, ledger: Ledger) -> None:
    named = ledger.spend(4_900, title="Ticket", merchant="Convenience fee")
    filed = ledger.spend(5_900, title="Bank", category_id=ledger.category("Fees & Charges"))
    ledger.spend(900_000, title="School fees")
    ledger.spend(80_000, title="Platform shoes")
    fee = {WasteRule.CONVENIENCE_FEE}
    assert _rules(finance.waste.analyse(MARCH)) == {named.id: fee, filed.id: fee}


def test_top_five_groups_by_payee(finance: FinanceServices, ledger: Ledger) -> None:
    for number in range(1, 7):
        ledger.spend(number * 10_000, title=f"Thing {number}", justification=UNWANTED)
    ledger.spend(15_000, title="thing 5", justification=UNWANTED)
    top = finance.waste.analyse(MARCH).top
    assert [(t.name, t.amount_minor, t.count) for t in top] == [
        ("Thing 5", 65_000, 2),
        ("Thing 6", 60_000, 1),
        ("Thing 4", 40_000, 1),
        ("Thing 3", 30_000, 1),
        ("Thing 2", 20_000, 1),
    ]
