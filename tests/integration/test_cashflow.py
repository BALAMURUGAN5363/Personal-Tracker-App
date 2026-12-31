from __future__ import annotations

import random
from datetime import date
from decimal import Decimal

import pytest

from app.core.constants import (
    CategoryType,
    Justification,
    Necessity,
    PaymentMethod,
    SystemCategory,
    TransactionType,
)
from app.core.date_utils import DateRange
from app.core.exceptions import ValidationError
from app.schemas.finance import OpeningBalance
from app.services.finance import FinanceServices
from tests.ledger import APRIL, MARCH, Ledger, closing

# --- Paise ----------------------------------------------------------------------------


def test_many_small_amounts_add_up_exactly(finance: FinanceServices, ledger: Ledger) -> None:
    """0.10 added ten times is not 1.00 in floating point."""
    for _ in range(10):
        ledger.spend(10)
    ledger.receive(100)
    summary = finance.cashflow.summary(MARCH)
    assert (summary.expenditure_minor, summary.savings_minor) == (100, 0)


def test_very_large_amounts_stay_exact(finance: FinanceServices, ledger: Ledger) -> None:
    ledger.receive(10**14)
    ledger.receive(10**14 - 1)
    assert finance.cashflow.summary(MARCH).income_minor == 2 * 10**14 - 1


# --- Income is only what was earned ---------------------------------------------------


def test_other_credits_are_not_income(finance: FinanceServices, ledger: Ledger) -> None:
    ledger.open_with(700_000, ledger.icici)
    ledger.receive(6_100_000, SystemCategory.SALARY, repeats_monthly=True)
    ledger.receive(1_000_000, SystemCategory.BONUS)
    finance.income.record(
        category_id=ledger.category("Interest", CategoryType.INCOME),
        account_id=ledger.sbi,
        amount_minor=2_500,
        received_on=MARCH.end,
    )
    ledger.receive(50_000, SystemCategory.REFUND)
    ledger.receive(30_000, SystemCategory.REIMBURSEMENT)
    ledger.receive(20_000, SystemCategory.ALLOWANCE_RECEIVED, account=ledger.cash)
    ledger.move(
        10_000,
        ledger.icici,
        ledger.cash,
        category_id=ledger.system(SystemCategory.ALLOWANCE_TRANSFER),
    )

    income = finance.income.breakdown(MARCH)
    assert income.salary_minor == 6_100_000
    assert income.bonus_minor == 1_000_000
    assert income.other_minor == 2_500
    assert income.earned_minor == 7_102_500
    assert (income.recurring_minor, income.variable_minor) == (6_100_000, 1_002_500)
    assert income.refunds_minor == 50_000
    assert income.reimbursements_minor == 30_000
    assert income.allowances_minor == 30_000
    assert income.last_month_balance_minor == 700_000

    summary = finance.cashflow.summary(MARCH)
    assert summary.income_minor == 7_102_500
    assert summary.refunds_minor == 100_000
    assert summary.expenditure_minor == 0


def test_the_type_follows_the_category(ledger: Ledger) -> None:
    assert ledger.receive(1).transaction_type is TransactionType.INCOME
    refund = ledger.receive(1, SystemCategory.REFUND)
    assert refund.transaction_type is TransactionType.REFUND
    assert refund.title == "Purchase Refund"


def test_an_expense_category_cannot_be_income(finance: FinanceServices, ledger: Ledger) -> None:
    with pytest.raises(ValidationError, match="what kind of money"):
        finance.income.record(
            category_id=ledger.category("Groceries"),
            account_id=ledger.icici,
            amount_minor=1,
            received_on=MARCH.start,
        )


# --- Transfers ------------------------------------------------------------------------


def test_transfers_change_balances_only(finance: FinanceServices, ledger: Ledger) -> None:
    ledger.receive(6_100_000, envelope_id=ledger.family)
    ledger.spend(500_000, envelope_id=ledger.family)
    before = finance.cashflow.summary(MARCH)

    ledger.move(900_000, ledger.icici, ledger.sbi, from_envelope_id=ledger.family)
    ledger.move(400_000, ledger.sbi, ledger.canara)
    ledger.move(
        600_000,
        ledger.icici,
        ledger.icici,
        from_envelope_id=ledger.family,
        to_envelope_id=ledger.personal,
    )
    assert finance.cashflow.summary(MARCH) == before

    sheet = finance.cashflow.balances(MARCH)
    assert closing(sheet) == {
        "ICICI Bank": 4_700_000,
        "SBI Bank": 500_000,
        "Canara Bank": 400_000,
        "Credit Card": 0,
        "Cash": 0,
    }
    icici = sheet.accounts[0]
    assert [e.closing_minor for e in icici.envelopes] == [4_100_000, 600_000, 0, 0]
    # Moving between envelopes is neither a credit nor a debit of the bank account.
    assert (icici.credit_minor, icici.debit_minor) == (6_100_000, 1_400_000)
    assert icici.spend_minor == 500_000
    family = icici.envelopes[0]
    assert (family.debit_minor, family.spend_minor) == (2_000_000, 500_000)


def test_cash_withdrawal_is_not_spending_until_spent(
    finance: FinanceServices, ledger: Ledger
) -> None:
    ledger.open_with(300_000, ledger.icici)
    moved = ledger.move(200_000, ledger.icici, ledger.cash)
    assert moved.category_name == "Cash Withdrawal"
    ledger.spend(50_000, account=ledger.cash)
    summary = finance.cashflow.summary(MARCH)
    assert summary.expenditure_minor == 50_000
    assert summary.total_balance_minor == 100_000
    assert summary.available_balance_minor == 250_000


@pytest.mark.parametrize(
    ("source", "target", "category"),
    [
        ("icici", "sbi", "Account Transfer"),
        ("icici", "card", "Credit Card Bill"),
        ("sbi", "cash", "Cash Withdrawal"),
    ],
)
def test_transfer_categories_are_filled_in(
    ledger: Ledger, source: str, target: str, category: str
) -> None:
    entry = ledger.move(100, getattr(ledger, source), getattr(ledger, target))
    assert entry.category_name == entry.title == category


# --- Balances over time ---------------------------------------------------------------


def test_each_month_opens_with_the_last_closing(finance: FinanceServices, ledger: Ledger) -> None:
    ledger.open_with(1_000_000, ledger.canara)
    ledger.move(300_000, ledger.icici, ledger.canara)
    ledger.spend(50_000, account=ledger.canara)
    ledger.spend(20_000, account=ledger.canara, on=date(2026, 4, 5))
    march = finance.cashflow.balances(MARCH).accounts[2]
    april = finance.cashflow.balances(APRIL).accounts[2]
    assert (march.opening_minor, march.closing_minor) == (1_000_000, 1_250_000)
    assert (april.opening_minor, april.closing_minor) == (1_250_000, 1_230_000)


def test_entries_before_the_opening_date_do_not_change_todays_balance(
    finance: FinanceServices, ledger: Ledger
) -> None:
    """Older history explains the opening balance; it does not add to it."""
    ledger.open_with(1_000_000, ledger.sbi, on=APRIL.start)
    ledger.spend(200_000, account=ledger.sbi, on=date(2026, 3, 10))
    ledger.spend(100_000, account=ledger.sbi, on=APRIL.start)
    march = finance.cashflow.balances(MARCH).accounts[1]
    april = finance.cashflow.balances(APRIL).accounts[1]
    assert (march.opening_minor, march.closing_minor) == (1_200_000, 1_000_000)
    assert (april.opening_minor, april.closing_minor) == (1_000_000, 900_000)


def test_envelope_opening_balances_add_to_the_account(
    finance: FinanceServices, ledger: Ledger
) -> None:
    finance.transactions.set_opening_balances(
        [
            OpeningBalance(account_id=ledger.icici, envelope_id=ledger.family, amount_minor=300),
            OpeningBalance(account_id=ledger.icici, envelope_id=ledger.savings, amount_minor=200),
            OpeningBalance(account_id=ledger.icici, amount_minor=50),
        ],
        MARCH.start,
    )
    icici = finance.cashflow.balances(MARCH).accounts[0]
    assert icici.closing_minor == 550
    assert [e.closing_minor for e in icici.envelopes] == [300, 0, 200, 50]


def test_balances_always_reconcile(finance: FinanceServices, ledger: Ledger) -> None:
    """Whatever is entered, closing = opening + credit - debit and nothing goes missing."""
    rng = random.Random(7)
    banks = [ledger.icici, ledger.sbi, ledger.canara, ledger.cash]
    ledger.open_with(5_000_000, ledger.icici, ledger.family)
    income = spent = 0
    for _ in range(120):
        day = date(2026, rng.choice([3, 4]), rng.randint(1, 30))
        amount = rng.randint(1, 100_000)
        match rng.randrange(4):
            case 0:
                ledger.receive(amount, on=day, account=rng.choice(banks))
                income += amount
            case 1:
                ledger.spend(amount, on=day, account=rng.choice([*banks, ledger.card]))
                spent += amount
            case 2:
                source, target = rng.sample(banks, 2)
                ledger.move(amount, source, target, on=day)
            case 3:
                ledger.move(amount, rng.choice(banks), ledger.card, on=day)
    march, april = finance.cashflow.balances(MARCH), finance.cashflow.balances(APRIL)
    for account in [*march.accounts, *april.accounts]:
        for part in [account, *account.envelopes]:
            assert part.closing_minor == part.opening_minor + part.credit_minor - part.debit_minor
    assert [a.closing_minor for a in march.accounts] == [a.opening_minor for a in april.accounts]
    assert april.available_minor == 5_000_000 + income - spent


# --- Credit card ----------------------------------------------------------------------


def test_card_purchase_counts_once(finance: FinanceServices, ledger: Ledger) -> None:
    ledger.open_with(1_000_000, ledger.icici)
    purchase = ledger.spend(250_000, account=ledger.card, payment_method=PaymentMethod.UPI)
    assert purchase.transaction_type is TransactionType.CREDIT_CARD_SPEND
    assert purchase.payment_method is PaymentMethod.CREDIT_CARD

    march = finance.cashflow.summary(MARCH)
    assert march.expenditure_minor == 250_000
    assert march.total_balance_minor == 1_000_000  # Nothing has left the bank yet.
    assert march.available_balance_minor == 750_000

    bill = finance.expenses.settle_card(
        from_account_id=ledger.icici,
        card_account_id=ledger.card,
        amount_minor=250_000,
        paid_on=date(2026, 4, 5),
    )
    assert bill.category_name == "Credit Card Bill"
    april = finance.cashflow.summary(APRIL)
    assert april.expenditure_minor == 0
    assert april.total_balance_minor == april.available_balance_minor == 750_000


def test_card_statement_reconciles(finance: FinanceServices, ledger: Ledger) -> None:
    ledger.open_with(-100_000, ledger.card)
    ledger.spend(300_000, account=ledger.card)
    ledger.receive(40_000, SystemCategory.REFUND, account=ledger.card)
    ledger.receive(5_000, SystemCategory.BONUS, account=ledger.card)
    ledger.move(20_000, ledger.card, ledger.cash)
    ledger.move(150_000, ledger.icici, ledger.card)
    march = finance.expenses.card_statement(ledger.card, MARCH)
    assert march.opening_owed_minor == 100_000
    assert march.purchases_minor == 300_000
    assert march.refunds_minor == 40_000
    assert march.payments_minor == 150_000
    assert march.other_minor == 15_000
    assert march.closing_owed_minor == 100_000 + 300_000 - 40_000 - 150_000 + 15_000
    april = finance.expenses.card_statement(ledger.card, APRIL)
    assert april.opening_owed_minor == april.closing_owed_minor == march.closing_owed_minor


def test_paying_more_than_is_owed_leaves_credit(finance: FinanceServices, ledger: Ledger) -> None:
    ledger.spend(100, account=ledger.card)
    ledger.move(150, ledger.icici, ledger.card)
    assert finance.expenses.card_statement(ledger.card, MARCH).closing_owed_minor == -50


def test_settlement_must_go_from_bank_to_card(finance: FinanceServices, ledger: Ledger) -> None:
    for source, target in [(ledger.icici, ledger.sbi), (ledger.card, ledger.sbi)]:
        with pytest.raises(ValidationError, match="bill payment"):
            finance.expenses.settle_card(
                from_account_id=source, card_account_id=target, amount_minor=1, paid_on=MARCH.start
            )
    with pytest.raises(ValidationError, match="credit card account"):
        finance.expenses.card_statement(ledger.sbi, MARCH)


# --- Classification -------------------------------------------------------------------


def test_the_two_dimensions_are_independent(finance: FinanceServices, ledger: Ledger) -> None:
    amounts = iter([1, 10, 100, 1_000, 10_000, 100_000, 1_000_000, 10_000_000, 100_000_000])
    expected = {(n, j): next(amounts) for n in Necessity for j in Justification}
    for (necessity, justification), amount in expected.items():
        account = ledger.card if amount % 3 else ledger.icici
        ledger.spend(amount, necessity=necessity, justification=justification, account=account)

    totals = finance.expenses.classification_totals(MARCH)
    assert totals.total_minor == 111_111_111
    for n in Necessity:
        assert totals.by_necessity[n] == sum(expected[n, j] for j in Justification)
    for j in Justification:
        assert totals.by_justification[j] == sum(expected[n, j] for n in Necessity)
    assert sum(totals.by_necessity.values()) == sum(totals.by_justification.values())

    summary = finance.cashflow.summary(MARCH)
    assert (
        summary.essential_minor + summary.non_essential_minor + summary.unclassified_minor
        == summary.expenditure_minor
        == totals.total_minor
    )
    assert summary.unwanted_minor == totals.by_justification[Justification.UNWANTED]


def test_classifying_one_dimension_keeps_the_other(
    finance: FinanceServices, ledger: Ledger
) -> None:
    entry = ledger.spend(100, category_id=ledger.category("Groceries"))
    assert (entry.necessity, entry.justification) == (
        Necessity.ESSENTIAL,
        Justification.NEEDS_REVIEW,
    )
    finance.expenses.classify([entry.id], justification=Justification.UNWANTED)
    after = finance.transactions.get(entry.id)
    assert (after.necessity, after.justification) == (Necessity.ESSENTIAL, Justification.UNWANTED)


# --- Empty and zero cases -------------------------------------------------------------


def test_no_data_gives_zeros_and_no_ratios(finance: FinanceServices) -> None:
    summary = finance.cashflow.summary(MARCH)
    assert summary.income_minor == summary.expenditure_minor == summary.savings_minor == 0
    assert summary.savings_rate is None
    assert summary.essential_share is None
    assert summary.non_essential_share is None
    assert summary.unwanted_share is None
    data = finance.cashflow.dashboard(MARCH, today=date(2026, 3, 5))
    assert data.categories == []
    assert len(data.trend) == 5


def test_spending_without_income(finance: FinanceServices, ledger: Ledger) -> None:
    ledger.spend(100_000)
    ledger.receive(30_000, SystemCategory.REFUND)
    summary = finance.cashflow.summary(MARCH)
    assert summary.savings_minor == -100_000
    assert summary.savings_rate is None
    assert summary.unwanted_share == Decimal("0.0")


def test_savings_rate(finance: FinanceServices, ledger: Ledger) -> None:
    ledger.receive(300_000)
    ledger.spend(100_000)
    assert finance.cashflow.summary(MARCH).savings_rate == Decimal("66.7")
    ledger.spend(300_000)
    assert finance.cashflow.summary(MARCH).savings_rate == Decimal("-33.3")


# --- Chart data -----------------------------------------------------------------------


def test_chart_data_matches_the_cards(finance: FinanceServices, ledger: Ledger) -> None:
    year = DateRange(date(2026, 1, 1), date(2026, 12, 31))
    ledger.receive(500_000, on=date(2026, 2, 1))
    ledger.spend(1_000, category_id=ledger.category("Medical"))
    ledger.spend(3_000, category_id=ledger.category("Travel"), on=date(2026, 4, 9))
    ledger.spend(500)
    data = finance.cashflow.dashboard(year, today=date(2026, 5, 20))
    assert [p.start.month for p in data.monthly] == [1, 2, 3, 4, 5]
    assert not data.trend_is_daily
    assert sum(p.income_minor for p in data.monthly) == data.summary.income_minor
    assert sum(p.expenditure_minor for p in data.monthly) == data.summary.expenditure_minor
    assert [(c.name, c.amount_minor) for c in data.categories] == [
        ("Travel", 3_000),
        ("Medical", 1_000),
        ("No category", 500),
    ]


def test_entries_dated_ahead_are_still_drawn(finance: FinanceServices, ledger: Ledger) -> None:
    ledger.spend(700, on=date(2026, 3, 20))
    data = finance.cashflow.dashboard(MARCH, today=date(2026, 3, 2))
    assert data.trend[-1].start == date(2026, 3, 20)
    assert sum(p.expenditure_minor for p in data.trend) == 700


def test_a_very_long_period_starts_at_the_first_entry(
    finance: FinanceServices, ledger: Ledger
) -> None:
    ledger.spend(700)
    ages = DateRange(date(1990, 1, 1), date(2026, 4, 30))
    data = finance.cashflow.dashboard(ages, today=date(2026, 4, 30))
    assert [p.start for p in data.monthly] == [date(2026, 3, 1), date(2026, 4, 1)]
