from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy.orm import Session, sessionmaker

from app.core.constants import (
    DueState,
    Frequency,
    Necessity,
    Priority,
    SystemCategory,
    TransactionStatus,
    TransactionType,
)
from app.core.exceptions import ConfirmationRequiredError, NotFoundError, ValidationError
from app.database.session import session_scope
from app.models import EssentialNeed
from app.schemas.common import validated
from app.schemas.planning import CommitmentInput, CommitmentRead, EssentialInput, EssentialRead
from app.services.finance import FinanceServices
from tests.ledger import APRIL, MARCH, Ledger

TODAY = date(2026, 3, 15)


def _need(name: str = "Rent", amount: int = 100_000, **extra: object) -> EssentialInput:
    values = {"due_day": 5, "start_date": date(2026, 1, 1)} | extra
    return validated(EssentialInput, name=name, expected_amount_minor=amount, **values)


def _essential(finance: FinanceServices, need_id: int, month: date = MARCH.start) -> EssentialRead:
    rows = finance.essentials.month(month, today=TODAY).rows
    return next(row for row in rows if row.id == need_id)


def _commitment(finance: FinanceServices, row_id: int, month: date = MARCH.start) -> CommitmentRead:
    rows = finance.recurring.month(month, today=TODAY).rows
    return next(row for row in rows if row.id == row_id)


def _recharge(ledger: Ledger, amount: int = 29_900, title: str = "Recharge") -> CommitmentInput:
    entry = ledger.services.expenses.prepare(
        account_id=ledger.icici,
        envelope_id=ledger.family,
        amount_minor=amount,
        spent_on=date(2026, 1, 1),
        title=title,
        category_id=ledger.category("Mobile & Internet"),
        status=TransactionStatus.COMPLETED if amount else TransactionStatus.SKIPPED,
    )
    return CommitmentInput(entry=entry, due_day=3, start_date=date(2026, 1, 1))


# --- Coverage -------------------------------------------------------------------------


def test_coverage_is_income_over_expected_essentials(
    finance: FinanceServices, ledger: Ledger
) -> None:
    ledger.receive(450_000)
    ledger.receive(99_000, SystemCategory.REFUND)  # Not income.
    finance.essentials.create(_need("Rent", 200_000))
    finance.essentials.create(_need("Fuel", 100_000, is_mandatory=False))
    stopped = finance.essentials.create(_need("Old", 900_000))
    finance.essentials.set_active(stopped, False)
    finance.essentials.create(_need("Yearly", 900_000, frequency=Frequency.YEARLY))
    month = finance.essentials.month(MARCH.start, today=TODAY)
    assert month.expected_minor == 300_000
    assert month.mandatory_minor == 200_000
    assert month.coverage_ratio == Decimal("1.50")


def test_coverage_without_essentials_or_income(finance: FinanceServices, ledger: Ledger) -> None:
    ledger.receive(450_000)
    assert finance.essentials.month(MARCH.start).coverage_ratio is None
    finance.essentials.create(_need())
    assert finance.essentials.month(APRIL.start).coverage_ratio == Decimal("0.00")


# --- Managing essentials --------------------------------------------------------------


def test_essentials_are_listed_by_priority(finance: FinanceServices) -> None:
    for name, priority in (("C", Priority.P4_OPTIONAL), ("B", Priority.P2_REQUIRED)):
        finance.essentials.create(_need(name, priority=priority))
    finance.essentials.create(_need("A", priority=Priority.P1_CRITICAL))
    assert [r.name for r in finance.essentials.month(MARCH.start).rows] == ["A", "B", "C"]


def test_essential_round_trip(finance: FinanceServices, ledger: Ledger) -> None:
    data = _need(
        category_id=ledger.category("Rent & Housing"),
        priority=Priority.P1_CRITICAL,
        is_mandatory=False,
        notes="by transfer",
    )
    need_id = finance.essentials.create(_need("Other"))
    finance.essentials.update(need_id, data)
    row = _essential(finance, need_id)
    assert EssentialInput(**row.model_dump(include=set(EssentialInput.model_fields))) == data
    assert row.category_name == "Rent & Housing"


@pytest.mark.parametrize(
    "bad", [{"amount": 0}, {"amount": -5}, {"name": " "}, {"due_day": 0}, {"due_day": 32}]
)
def test_bad_essentials_are_refused(bad: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        _need(**bad)  # type: ignore[arg-type]


def test_essential_rules_against_the_database(finance: FinanceServices, ledger: Ledger) -> None:
    need_id = finance.essentials.create(_need("Rent"))
    with pytest.raises(ValidationError, match="already an essential"):
        finance.essentials.create(_need("RENT"))
    finance.essentials.update(need_id, _need("rent"))
    salary = ledger.system(SystemCategory.SALARY)
    with pytest.raises(ValidationError, match="expense category"):
        finance.essentials.create(_need("X", category_id=salary))


def test_deleting_an_essential_keeps_its_payments(finance: FinanceServices) -> None:
    need_id = finance.essentials.create(_need())
    paid = _pay(finance, need_id)
    with pytest.raises(ConfirmationRequiredError, match="Delete “Rent”"):
        finance.essentials.delete(need_id)
    finance.essentials.delete(need_id, confirmed=True)
    assert finance.transactions.get(paid).amount_minor == 100_000
    with pytest.raises(NotFoundError):
        finance.essentials.set_active(need_id, True)


def _pay(finance: FinanceServices, need_id: int, amount: int = 100_000) -> int:
    account = finance.transactions.accounts()[0].id
    return finance.essentials.pay(
        need_id, amount_minor=amount, paid_on=date(2026, 3, 4), account_id=account
    ).id


# --- Paying essentials ----------------------------------------------------------------


def test_paying_covers_only_that_month(finance: FinanceServices) -> None:
    need_id = finance.essentials.create(_need())
    assert _essential(finance, need_id).standing.state is DueState.OVERDUE
    transaction = finance.transactions.get(_pay(finance, need_id, 95_000))
    assert transaction.necessity is Necessity.ESSENTIAL
    assert _essential(finance, need_id).standing.state is DueState.PAID
    assert _essential(finance, need_id, APRIL.start).standing.state is DueState.DUE
    month = finance.essentials.month(MARCH.start, today=TODAY)
    assert (month.paid_minor, month.remaining_minor) == (95_000, 0)


def test_mark_unpaid_keeps_the_expense(finance: FinanceServices) -> None:
    need_id = finance.essentials.create(_need())
    paid = _pay(finance, need_id)
    assert finance.essentials.mark_unpaid(need_id, MARCH.start) == 1
    assert _essential(finance, need_id).standing.state is DueState.OVERDUE
    assert finance.transactions.get(paid).amount_minor == 100_000
    finance.transactions.undo()
    assert _essential(finance, need_id).standing.state is DueState.PAID


def test_an_existing_expense_can_settle_an_essential(
    finance: FinanceServices, ledger: Ledger
) -> None:
    need_id = finance.essentials.create(_need())
    other = ledger.spend(5_000, title="Other")
    match = ledger.spend(100_000, title="rent")
    ledger.receive(100_000)
    found = finance.transactions.payment_candidates(
        "essential_need_id", MARCH, name="Rent", amount_minor=100_000
    )
    assert [row.id for row in found] == [match.id, other.id]
    finance.essentials.link(need_id, match.id)
    assert _essential(finance, need_id).standing.transaction_ids == (match.id,)
    assert finance.transactions.search().outflow_minor == 105_000
    left = finance.transactions.payment_candidates("essential_need_id", MARCH)
    assert [row.id for row in left] == [other.id]


def test_income_cannot_settle_an_essential(finance: FinanceServices, ledger: Ledger) -> None:
    need_id = finance.essentials.create(_need())
    with pytest.raises(ValidationError, match="Money received"):
        finance.essentials.link(need_id, ledger.receive(100_000).id)


def test_editing_a_payment_keeps_it_linked(finance: FinanceServices, ledger: Ledger) -> None:
    need_id = finance.essentials.create(_need())
    paid = _pay(finance, need_id)
    edited = finance.expenses.prepare(
        account_id=ledger.sbi, amount_minor=90_000, spent_on=date(2026, 3, 8), title="Rent"
    )
    finance.transactions.update(paid, edited)
    assert _essential(finance, need_id).standing.paid_minor == 90_000


def test_undo_survives_a_deleted_essential(finance: FinanceServices) -> None:
    need_id = finance.essentials.create(_need())
    paid = _pay(finance, need_id)
    finance.transactions.delete([paid], confirmed=True)
    finance.essentials.delete(need_id, confirmed=True)
    finance.transactions.undo()
    assert finance.transactions.get(paid).title == "Rent"


def test_an_old_row_without_a_start_date_still_works(
    finance: FinanceServices, factory: sessionmaker[Session]
) -> None:
    with session_scope(factory) as session:
        session.add(EssentialNeed(name="Old", expected_amount_minor=100))
    today = date.today()
    (row,) = finance.essentials.month(today).rows
    assert row.start_date.day == 1 and row.standing.times_due == 1


# --- Repeating commitments ------------------------------------------------------------


def test_commitment_paid_skipped_and_unpaid(finance: FinanceServices, ledger: Ledger) -> None:
    row_id = finance.recurring.create(_recharge(ledger))
    assert _commitment(finance, row_id).standing.state is DueState.OVERDUE

    paid = finance.recurring.pay(row_id, amount_minor=31_900, paid_on=date(2026, 3, 3))
    assert (paid.title, paid.envelope_id, paid.is_recurring) == ("Recharge", ledger.family, True)
    assert paid.category_name == "Mobile & Internet"
    assert _commitment(finance, row_id).standing.state is DueState.PAID

    skipped = finance.recurring.skip(row_id, APRIL.start)
    assert (skipped.amount_minor, skipped.transaction_date) == (0, date(2026, 4, 3))
    month = finance.recurring.month(APRIL.start, today=TODAY)
    assert month.rows[0].standing.state is DueState.SKIPPED
    assert (month.expected_minor, month.remaining_minor) == (0, 0)

    assert finance.recurring.mark_unpaid(row_id, APRIL.start) == 1
    with pytest.raises(NotFoundError):
        finance.transactions.get(skipped.id)
    assert finance.recurring.mark_unpaid(row_id, MARCH.start) == 1
    assert finance.transactions.get(paid.id).is_recurring is False


def test_paying_from_the_card_becomes_a_card_purchase(
    finance: FinanceServices, ledger: Ledger
) -> None:
    row_id = finance.recurring.create(_recharge(ledger))
    paid = finance.recurring.pay(
        row_id, amount_minor=29_900, paid_on=date(2026, 3, 3), account_id=ledger.card
    )
    assert paid.transaction_type is TransactionType.CREDIT_CARD_SPEND
    assert paid.envelope_id is None


def test_a_card_bill_is_a_commitment_but_not_spending(
    finance: FinanceServices, ledger: Ledger
) -> None:
    entry = finance.cashflow.prepare_transfer(
        from_account_id=ledger.icici,
        from_envelope_id=ledger.family,
        to_account_id=ledger.card,
        amount_minor=0,
        moved_on=date(2026, 1, 1),
        status=TransactionStatus.SKIPPED,
    )
    row_id = finance.recurring.create(
        CommitmentInput(entry=entry, due_day=20, start_date=date(2026, 1, 1))
    )
    row = _commitment(finance, row_id)
    assert (row.title, row.amount_minor, row.standing.state) == (
        "Credit Card Bill",
        0,
        DueState.DUE,
    )
    assert row.place == "ICICI Bank · Family Expenses → Credit Card"
    finance.recurring.pay(row_id, amount_minor=70_000, paid_on=date(2026, 3, 14))
    assert _commitment(finance, row_id).standing.state is DueState.PAID
    assert finance.cashflow.summary(MARCH).expenditure_minor == 0


def test_repeating_income_is_not_a_commitment(finance: FinanceServices, ledger: Ledger) -> None:
    ledger.receive(100, repeats_monthly=True)
    ledger.spend(200, title="Gym", repeats_monthly=True)
    assert [r.title for r in finance.recurring.month(MARCH.start).rows] == ["Gym"]


def test_editing_and_deleting_a_commitment(finance: FinanceServices, ledger: Ledger) -> None:
    row_id = finance.recurring.create(_recharge(ledger))
    paid = finance.recurring.pay(row_id, amount_minor=29_900, paid_on=date(2026, 3, 3))
    finance.recurring.update(row_id, _recharge(ledger, 35_000, "New plan"))
    row = _commitment(finance, row_id)
    assert (row.title, row.amount_minor, row.standing.state) == ("New plan", 35_000, DueState.PAID)
    finance.recurring.set_active(row_id, False)
    month = finance.recurring.month(APRIL.start)
    assert (month.rows[0].is_active, month.expected_minor) == (False, 0)
    with pytest.raises(ConfirmationRequiredError):
        finance.recurring.delete(row_id)
    finance.recurring.delete(row_id, confirmed=True)
    assert finance.transactions.get(paid.id).is_recurring is False


def test_commitment_dates_must_be_in_order(ledger: Ledger) -> None:
    data = _recharge(ledger)
    with pytest.raises(ValidationError, match="end date"):
        validated(
            CommitmentInput,
            entry=data.entry,
            start_date=date(2026, 3, 2),
            end_date=date(2026, 3, 1),
        )


# --- Reminders ------------------------------------------------------------------------


def _reminders(finance: FinanceServices, today: date) -> list[tuple[str, int, int, bool]]:
    return [
        (r.name, r.due_on.month, r.due_on.day, r.is_overdue)
        for r in finance.recurring.reminders(today=today)
    ]


def test_reminders_cover_overdue_and_the_next_few_days(
    finance: FinanceServices, ledger: Ledger
) -> None:
    march = {"start_date": MARCH.start}
    finance.essentials.create(_need("Late", due_day=10, **march))
    finance.essentials.create(_need("Today", due_day=15, **march))
    finance.essentials.create(_need("Soon", due_day=20, **march))
    finance.essentials.create(_need("Later", due_day=21, **march))
    paid = finance.essentials.create(_need("Paid", due_day=4, **march))
    _pay(finance, paid)
    stopped = finance.essentials.create(_need("Stopped", due_day=4, **march))
    finance.essentials.set_active(stopped, False)
    assert _reminders(finance, TODAY) == [
        ("Late", 3, 10, True),
        ("Today", 3, 15, False),
        ("Soon", 3, 20, False),
    ]


def test_reminders_reach_across_the_end_of_a_month(
    finance: FinanceServices, ledger: Ledger
) -> None:
    row_id = finance.recurring.create(
        _recharge(ledger).model_copy(update={"start_date": MARCH.start})
    )
    finance.recurring.pay(row_id, amount_minor=100, paid_on=date(2026, 3, 3))
    assert _reminders(finance, date(2026, 3, 30)) == [("Recharge", 4, 3, False)]
    # Unpaid in April: still remembered in May, until something is paid.
    assert ("Recharge", 4, 3, True) in _reminders(finance, date(2026, 5, 1))
    finance.recurring.pay(row_id, amount_minor=100, paid_on=date(2026, 5, 1))
    assert _reminders(finance, date(2026, 5, 1)) == []


def test_one_thing_listed_twice_is_reminded_once(finance: FinanceServices, ledger: Ledger) -> None:
    start = {"start_date": MARCH.start}
    finance.recurring.create(_recharge(ledger).model_copy(update=start))
    finance.essentials.create(_need("recharge", due_day=3, **start))
    assert len(finance.recurring.reminders(today=TODAY)) == 1
