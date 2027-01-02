from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.constants import (
    CategoryType,
    Justification,
    Necessity,
    PaymentMethod,
    SystemCategory,
    TransactionStatus,
    TransactionType,
)
from app.core.exceptions import (
    ConfirmationRequiredError,
    NotFoundError,
    UndoError,
    ValidationError,
)
from app.database.session import session_scope
from app.models import (
    AuditLog,
    FinanceTransaction,
    RecurringTransaction,
    TransactionTag,
)
from app.schemas.finance import BulkEdit, TransactionFilter
from app.services.finance import FinanceServices
from tests.ledger import MARCH, Ledger


def _titles(finance: FinanceServices, **filters: object) -> set[str]:
    page = finance.transactions.search(TransactionFilter(**filters))  # type: ignore[arg-type]
    assert page.total_count == len(page.rows)
    return {row.title for row in page.rows}


@pytest.fixture
def sample(ledger: Ledger) -> Ledger:
    """One entry of every type."""
    ledger.receive(5_000_000, title="Salary", envelope_id=ledger.family, repeats_monthly=True)
    ledger.receive(120_000, SystemCategory.REFUND, title="Returned shoes", account=ledger.sbi)
    ledger.spend(
        29_950,
        title="Milk 100% fresh",
        merchant="Corner Shop",
        category_id=ledger.category("Groceries"),
        envelope_id=ledger.family,
        justification=Justification.JUSTIFIED,
        payment_method=PaymentMethod.UPI,
    )
    ledger.spend(
        250_000,
        title="Headphones",
        merchant="Online Store",
        category_id=ledger.category("Shopping"),
        account=ledger.card,
        justification=Justification.UNWANTED,
        on=date(2026, 3, 20),
    )
    ledger.move(100_000, ledger.icici, ledger.sbi, title="To SBI")
    ledger.move(250_000, ledger.icici, ledger.card, title="Card bill", on=date(2026, 4, 2))
    ledger.move(
        70_000,
        ledger.icici,
        ledger.icici,
        from_envelope_id=ledger.family,
        to_envelope_id=ledger.personal,
        title="Family to personal",
    )
    return ledger


# --- Search ---------------------------------------------------------------------------


def test_each_filter(finance: FinanceServices, sample: Ledger) -> None:
    assert len(_titles(finance)) == 7
    assert _titles(finance, text="online") == {"Headphones"}
    assert _titles(finance, text="MILK") == {"Milk 100% fresh"}
    assert _titles(finance, title="online") == set()
    assert _titles(finance, merchant="corner") == {"Milk 100% fresh"}
    assert _titles(finance, date_from=date(2026, 4, 1)) == {"Card bill"}
    assert _titles(finance, date_to=date(2026, 3, 1)) == {"Salary", "Returned shoes"}
    assert _titles(finance, category_id=sample.category("Shopping")) == {"Headphones"}
    assert _titles(finance, account_id=sample.sbi) == {"Returned shoes", "To SBI"}
    assert _titles(finance, account_id=sample.card) == {"Headphones", "Card bill"}
    assert _titles(finance, envelope_id=sample.personal) == {"Family to personal"}
    assert _titles(finance, justification=Justification.UNWANTED) == {"Headphones"}
    assert _titles(finance, payment_method=PaymentMethod.UPI) == {"Milk 100% fresh"}
    assert _titles(finance, min_amount_minor=250_000, max_amount_minor=250_000) == {
        "Headphones",
        "Card bill",
    }
    assert _titles(finance, is_recurring=True) == {"Salary"}
    assert len(_titles(finance, is_recurring=False)) == 6
    assert _titles(finance, transaction_type=TransactionType.REFUND) == {"Returned shoes"}


def test_filters_combine(finance: FinanceServices, sample: Ledger) -> None:
    assert _titles(finance, account_id=sample.icici, text="card") == {"Card bill"}
    assert _titles(finance, necessity=Necessity.ESSENTIAL, account_id=sample.card) == set()


def test_classification_filters_only_match_spending(
    finance: FinanceServices, sample: Ledger
) -> None:
    """Income is stored as unclassified but was never waiting to be classified."""
    sample.spend(100, title="Unsorted")
    assert _titles(finance, necessity=Necessity.UNCLASSIFIED) == {"Unsorted"}
    assert _titles(finance, justification=Justification.NEEDS_REVIEW) == {"Unsorted"}


def test_wildcards_are_ordinary_characters(finance: FinanceServices, sample: Ledger) -> None:
    assert _titles(finance, text="100%") == {"Milk 100% fresh"}
    assert _titles(finance, text="_") == set()


def test_paging_covers_everything_once(finance: FinanceServices, ledger: Ledger) -> None:
    for number in range(25):
        ledger.spend(100 + number, title=f"Entry {number}")
    pages = [finance.transactions.search(offset=offset, limit=10) for offset in (0, 10, 20)]
    ids = [row.id for page in pages for row in page.rows]
    assert [len(page.rows) for page in pages] == [10, 10, 5]
    assert ids == sorted(ids, reverse=True) and len(set(ids)) == 25
    # Totals are for the whole result, not the page.
    assert {page.outflow_minor for page in pages} == {sum(range(100, 125))}


# --- Inflow and outflow ---------------------------------------------------------------


@pytest.mark.parametrize("side", [None, "icici", "sbi", "card", "family", "personal"])
def test_totals_match_the_rows(finance: FinanceServices, sample: Ledger, side: str | None) -> None:
    """The totals come from SQL and the rows from Python, so they must agree."""
    filters = TransactionFilter()
    if side in ("family", "personal"):
        filters = TransactionFilter(envelope_id=getattr(sample, side))
    elif side:
        filters = TransactionFilter(account_id=getattr(sample, side))
    page = finance.transactions.search(filters)
    assert page.rows
    for column in ("inflow_minor", "outflow_minor", "transfer_minor"):
        assert getattr(page, column) == sum(getattr(row, column) or 0 for row in page.rows)
    for row in page.rows:
        used = [row.inflow_minor, row.outflow_minor, row.transfer_minor]
        assert [value for value in used if value is not None] == [row.amount_minor]


def test_a_transfer_is_neutral_until_one_side_is_chosen(
    finance: FinanceServices, sample: Ledger
) -> None:
    everything = finance.transactions.search()
    assert everything.inflow_minor == 5_000_000 + 120_000
    assert everything.outflow_minor == 29_950 + 250_000
    assert everything.transfer_minor == 100_000 + 250_000 + 70_000

    sbi = finance.transactions.search(TransactionFilter(account_id=sample.sbi))
    assert (sbi.inflow_minor, sbi.outflow_minor) == (120_000 + 100_000, 0)
    icici = finance.transactions.search(TransactionFilter(account_id=sample.icici))
    assert icici.outflow_minor == 29_950 + 100_000 + 250_000
    assert icici.transfer_minor == 70_000


# --- Rules ----------------------------------------------------------------------------


def test_references_are_checked(finance: FinanceServices, ledger: Ledger) -> None:
    with pytest.raises(ValidationError, match="envelope"):
        ledger.spend(100, account=ledger.sbi, envelope_id=ledger.family)
    with pytest.raises(ValidationError, match="not a category"):
        ledger.spend(100, category_id=ledger.system(SystemCategory.SALARY))
    with pytest.raises(ValidationError):
        ledger.spend(100, account=999)
    entry = ledger.spend(100)
    data = finance.expenses.prepare(
        account_id=ledger.icici, amount_minor=100, spent_on=MARCH.start, title="X"
    )
    with pytest.raises(NotFoundError):
        finance.transactions.update(entry.id + 1, data)
    wrong = data.model_copy(update={"transaction_type": TransactionType.CREDIT_CARD_SPEND})
    with pytest.raises(ValidationError, match="credit card account"):
        finance.transactions.create(wrong)
    assert finance.transactions.search().total_count == 1


# --- Changing and undoing -------------------------------------------------------------


def test_delete_asks_first(finance: FinanceServices, ledger: Ledger) -> None:
    entry = ledger.spend(29_950, title="Milk")
    with pytest.raises(ConfirmationRequiredError, match="Delete “Milk” \\(₹ 299.50\\)"):
        finance.transactions.delete([entry.id])
    assert finance.transactions.get(entry.id).title == "Milk"
    assert finance.transactions.delete([entry.id], confirmed=True) == 1
    with pytest.raises(NotFoundError):
        finance.transactions.get(entry.id)


def test_undo_reverses_each_change_in_turn(
    finance: FinanceServices, ledger: Ledger, factory: sessionmaker[Session]
) -> None:
    transactions = finance.transactions
    original = ledger.spend(29_950, title="Milk", merchant="Shop", notes="note")
    with session_scope(factory) as session:
        row = session.get_one(FinanceTransaction, original.id)
        row.tags = [TransactionTag(name="impulse")]
    original = transactions.get(original.id)
    changed = finance.expenses.prepare(
        account_id=ledger.card, amount_minor=1, spent_on=date(2026, 4, 1), title="Other"
    )
    edited = transactions.update(original.id, changed)
    assert edited.transaction_type is TransactionType.CREDIT_CARD_SPEND
    transactions.delete([original.id], confirmed=True)

    assert transactions.undo_description == "deleting “Other”"
    transactions.undo()
    assert transactions.get(original.id) == edited
    transactions.undo()
    assert transactions.get(original.id) == original
    with factory() as session:
        assert [t.name for t in session.get_one(FinanceTransaction, original.id).tags] == [
            "impulse"
        ]


def test_undoing_an_add(finance: FinanceServices, ledger: Ledger) -> None:
    ledger.spend(100)
    assert finance.transactions.undo() == "adding “Test spend”"
    assert finance.transactions.search().total_count == 0
    assert finance.transactions.undo_description is None
    with pytest.raises(UndoError, match="nothing to undo"):
        finance.transactions.undo()


def test_undo_refuses_to_overwrite_newer_changes(
    finance: FinanceServices, ledger: Ledger, factory: sessionmaker[Session]
) -> None:
    ledger.spend(100, title="First")
    second = ledger.spend(200, title="Second")
    with session_scope(factory) as session:
        session.get_one(FinanceTransaction, second.id).title = "Changed elsewhere"
    with pytest.raises(UndoError, match="changed since"):
        finance.transactions.undo()
    assert finance.transactions.get(second.id).title == "Changed elsewhere"
    assert finance.transactions.undo() == "adding “First”"


def test_bulk_edit_and_undo(finance: FinanceServices, ledger: Ledger) -> None:
    ids = [ledger.spend(100 + n, justification=Justification.JUSTIFIED).id for n in range(3)]
    fuel = ledger.category("Fuel & Transport")
    edit = BulkEdit(category_id=fuel, necessity=Necessity.ESSENTIAL)
    assert finance.transactions.bulk_edit(ids, edit) == 3
    for row in finance.transactions.search().rows:
        assert (row.category_id, row.necessity) == (fuel, Necessity.ESSENTIAL)
        assert row.justification is Justification.JUSTIFIED
    finance.transactions.undo()
    assert {row.category_id for row in finance.transactions.search().rows} == {None}


def test_bulk_edit_is_all_or_nothing(finance: FinanceServices, ledger: Ledger) -> None:
    spend, salary = ledger.spend(100), ledger.receive(100)
    with pytest.raises(ValidationError, match="1 of the 2 selected are not expenses"):
        finance.expenses.classify([spend.id, salary.id], necessity=Necessity.ESSENTIAL)
    groceries = BulkEdit(category_id=ledger.category("Groceries"))
    with pytest.raises(ValidationError, match="not a category"):
        finance.transactions.bulk_edit([spend.id, salary.id], groceries)
    assert finance.transactions.get(spend.id) == spend


def test_large_bulk_edit(
    finance: FinanceServices, ledger: Ledger, factory: sessionmaker[Session]
) -> None:
    with session_scope(factory) as session:
        rows = [
            FinanceTransaction(
                transaction_date=MARCH.start,
                transaction_type=TransactionType.EXPENSE,
                amount_minor=100,
                title="Many",
                account_id=ledger.icici,
            )
            for _ in range(510)
        ]
        session.add_all(rows)
        session.flush()
        ids = [row.id for row in rows]
    assert finance.expenses.classify(ids, justification=Justification.UNWANTED) == 510


def test_changes_are_audited(
    finance: FinanceServices, ledger: Ledger, factory: sessionmaker[Session]
) -> None:
    entry = ledger.spend(29_950)
    finance.expenses.classify([entry.id], necessity=Necessity.ESSENTIAL)
    finance.transactions.delete([entry.id], confirmed=True)
    finance.transactions.undo()
    with factory() as session:
        log = session.scalars(select(AuditLog).order_by(AuditLog.id)).all()
    assert [item.action for item in log] == ["create", "update", "delete", "restore"]
    assert log[0].new_values is not None and log[0].new_values["amount_minor"] == 29_950
    assert log[0].new_values["transaction_date"] == "2026-03-10"
    assert log[2].new_values is None


# --- Monthly commitments --------------------------------------------------------------


def _recurring_count(factory: sessionmaker[Session]) -> int:
    with factory() as session:
        return session.scalar(select(func.count(RecurringTransaction.id))) or 0


def test_repeating_entries_share_one_commitment(
    ledger: Ledger, factory: sessionmaker[Session]
) -> None:
    ledger.receive(100, title="Salary", repeats_monthly=True)
    ledger.receive(100, title="salary", repeats_monthly=True, on=date(2026, 4, 1))
    ledger.receive(100, title="Salary", repeats_monthly=True, account=ledger.sbi)
    assert _recurring_count(factory) == 2


def test_undo_removes_a_commitment_it_started(
    finance: FinanceServices, ledger: Ledger, factory: sessionmaker[Session]
) -> None:
    ledger.receive(100, repeats_monthly=True)
    ledger.receive(100, repeats_monthly=True, on=date(2026, 4, 1))
    finance.transactions.undo()
    assert _recurring_count(factory) == 1
    finance.transactions.undo()
    assert _recurring_count(factory) == 0


def test_skipped_and_pending_entries_are_listed_but_not_totalled(
    finance: FinanceServices, ledger: Ledger
) -> None:
    ledger.spend(0, status=TransactionStatus.SKIPPED)
    ledger.spend(5_000, status=TransactionStatus.PENDING)
    page = finance.transactions.search()
    assert (page.total_count, page.outflow_minor) == (2, 0)
    assert finance.cashflow.summary(MARCH).expenditure_minor == 0


def test_categories_by_kind(finance: FinanceServices, ledger: Ledger) -> None:
    kinds = [c.category_type for c in finance.income.categories()]
    assert kinds == sorted(kinds) and set(kinds) == {CategoryType.INCOME, CategoryType.REFUND}
