"""Create, change, find and undo transactions. All finance writes go through here."""

from __future__ import annotations

from collections import deque
from collections.abc import Collection, Iterable
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from app.core.constants import (
    CATEGORY_TYPE_FOR,
    INFLOW_TYPES,
    SPENDING_TYPES,
    AccountType,
    AuditAction,
    Frequency,
    SystemCategory,
    TransactionType,
)
from app.core.exceptions import (
    ConfirmationRequiredError,
    NotFoundError,
    UndoError,
    ValidationError,
)
from app.core.money_utils import format_inr
from app.database.session import session_scope
from app.models import AuditLog, FinanceTransaction, RecurringTransaction
from app.repositories.finance_repository import FinanceRepository
from app.schemas.finance import (
    AccountRead,
    BulkEdit,
    CategoryRead,
    OpeningBalance,
    TransactionFilter,
    TransactionInput,
    TransactionPage,
    TransactionRead,
)

UNDO_LIMIT = 50
PAGE_SIZE = 100
type Snapshot = dict[str, Any]

_COLUMNS = [c.key for c in FinanceTransaction.__table__.columns if c.key != "updated_at"]
_NOT_COMPARED = {"created_at"}


@dataclass(slots=True)
class _Change:
    """One row before and after. ``None`` means it did not exist."""

    row_id: int
    before: Snapshot | None
    after: Snapshot | None


@dataclass(slots=True)
class _UndoStep:
    description: str
    changes: list[_Change] = field(default_factory=list)
    created_recurring_id: int | None = None


class TransactionService:
    def __init__(self, factory: sessionmaker[Session]) -> None:
        self._factory = factory
        self._undo: deque[_UndoStep] = deque(maxlen=UNDO_LIMIT)

    # --- Reference data ---------------------------------------------------------------

    def accounts(self) -> list[AccountRead]:
        with self._factory() as session:
            return [
                AccountRead.model_validate(row) for row in FinanceRepository(session).accounts()
            ]

    def categories(self) -> list[CategoryRead]:
        with self._factory() as session:
            return [
                CategoryRead.model_validate(row) for row in FinanceRepository(session).categories()
            ]

    def set_opening_balances(self, balances: Iterable[OpeningBalance], as_of: date) -> None:
        """Record what the given accounts and envelopes held at the start of ``as_of``.

        The date applies to a whole account, so give all parts of an account together.
        """
        with session_scope(self._factory) as session:
            repo = FinanceRepository(session)
            for balance in balances:
                account = repo.account(balance.account_id)
                if account is None:
                    raise NotFoundError("That account no longer exists")
                target: Any = account
                if balance.envelope_id is not None:
                    target = repo.envelope(balance.envelope_id)
                    if target is None or target.account_id != account.id:
                        raise ValidationError("That envelope belongs to another account")
                old = {
                    "opening_balance_minor": target.opening_balance_minor,
                    "opening_balance_date": account.opening_balance_date,
                }
                target.opening_balance_minor = balance.amount_minor
                account.opening_balance_date = as_of
                new = {
                    "opening_balance_minor": balance.amount_minor,
                    "opening_balance_date": as_of,
                }
                if new != old:
                    _audit(repo, AuditAction.UPDATE, target.__tablename__, target.id, old, new)

    # --- Reading ----------------------------------------------------------------------

    def get(self, transaction_id: int) -> TransactionRead:
        with self._factory() as session:
            return _to_read(_require(FinanceRepository(session), transaction_id))

    def search(
        self,
        filters: TransactionFilter | None = None,
        *,
        offset: int = 0,
        limit: int = PAGE_SIZE,
    ) -> TransactionPage:
        """Newest first. Totals cover every match, not just the returned rows."""
        filters = filters or TransactionFilter()
        with self._factory() as session:
            repo = FinanceRepository(session)
            rows = repo.search(filters, offset=offset, limit=limit)
            totals = repo.search_totals(filters)
            return TransactionPage(
                rows=[_to_read(row, filters) for row in rows],
                total_count=totals.count,
                inflow_minor=totals.inflow_minor,
                outflow_minor=totals.outflow_minor,
                transfer_minor=totals.transfer_minor,
            )

    # --- Writing ----------------------------------------------------------------------

    def create(self, data: TransactionInput) -> TransactionRead:
        with session_scope(self._factory) as session:
            repo = FinanceRepository(session)
            data = _check_references(repo, data)
            step = _UndoStep(f"adding “{data.title}”")
            row = FinanceTransaction()
            _apply(repo, row, data, step)
            repo.add(row)
            session.flush()
            _record(repo, step, AuditAction.CREATE, row.id, None, _snapshot(row))
            session.refresh(row)
            result = _to_read(row)
        self._undo.append(step)
        return result

    def update(self, transaction_id: int, data: TransactionInput) -> TransactionRead:
        with session_scope(self._factory) as session:
            repo = FinanceRepository(session)
            row = _require(repo, transaction_id)
            data = _check_references(repo, data)
            step = _UndoStep(f"editing “{row.title}”")
            before = _snapshot(row)
            _apply(repo, row, data, step)
            session.flush()
            _record(repo, step, AuditAction.UPDATE, row.id, before, _snapshot(row))
            session.refresh(row)
            result = _to_read(row)
        self._undo.append(step)
        return result

    def delete(self, transaction_ids: Collection[int], *, confirmed: bool = False) -> int:
        """Delete transactions. Unless confirmed, raises with the question to ask first."""
        with session_scope(self._factory) as session:
            repo = FinanceRepository(session)
            rows = _require_all(repo, transaction_ids)
            what = f"“{rows[0].title}”" if len(rows) == 1 else f"{len(rows)} transactions"
            if not confirmed:
                detail = f" ({format_inr(rows[0].amount_minor)})" if len(rows) == 1 else ""
                raise ConfirmationRequiredError(f"Delete {what}{detail}?")
            step = _UndoStep(f"deleting {what}")
            for row in rows:
                _record(repo, step, AuditAction.DELETE, row.id, _snapshot(row), None)
                repo.delete(row)
        self._undo.append(step)
        return len(rows)

    def bulk_edit(self, transaction_ids: Collection[int], edit: BulkEdit) -> int:
        """Apply the same category or classification to many transactions, or to none."""
        with session_scope(self._factory) as session:
            repo = FinanceRepository(session)
            rows = _require_all(repo, transaction_ids)
            if edit.necessity or edit.justification:
                others = sum(row.transaction_type not in SPENDING_TYPES for row in rows)
                if others:
                    raise ValidationError(
                        f"Only expenses can be classified, and {others} of the "
                        f"{len(rows)} selected are not expenses"
                    )
            if edit.category_id is not None:
                for row in rows:
                    _check_category(repo, edit.category_id, row.transaction_type)
            step = _UndoStep(f"changing {len(rows)} transaction{'s' if len(rows) != 1 else ''}")
            for row in rows:
                before = _snapshot(row)
                if edit.category_id is not None:
                    row.category_id = edit.category_id
                if edit.necessity:
                    row.necessity = edit.necessity
                if edit.justification:
                    row.justification = edit.justification
                _record(repo, step, AuditAction.UPDATE, row.id, before, _snapshot(row))
        self._undo.append(step)
        return len(rows)

    # --- Undo -------------------------------------------------------------------------

    @property
    def undo_description(self) -> str | None:
        """What :meth:`undo` would reverse, such as ``adding “Salary”``."""
        return self._undo[-1].description if self._undo else None

    def undo(self) -> str:
        """Reverse the latest change made since launch and return its description."""
        if not self._undo:
            raise UndoError("There is nothing to undo")
        step = self._undo[-1]
        try:
            with session_scope(self._factory) as session:
                repo = FinanceRepository(session)
                for change in reversed(step.changes):
                    _revert(repo, change)
                session.flush()
                recurring_id = step.created_recurring_id
                if recurring_id is not None and not repo.recurring_in_use(recurring_id):
                    recurring = repo.recurring(recurring_id)
                    if recurring is not None:
                        repo.delete(recurring)
        except UndoError:
            # The records have moved on, so this step must not block the earlier ones.
            self._undo.pop()
            raise
        self._undo.pop()
        return step.description


# --- Direction ------------------------------------------------------------------------


def split_direction(
    row: FinanceTransaction, filters: TransactionFilter | None = None
) -> tuple[int | None, int | None, int | None]:
    """The amount as (inflow, outflow, transfer), with exactly one of them set.

    Between the user's own accounts money is neither gained nor lost, so a transfer is
    only an inflow or outflow when the filter looks at one account or envelope.
    """
    amount = row.amount_minor
    if row.transaction_type in INFLOW_TYPES:
        return amount, None, None
    if row.transaction_type in SPENDING_TYPES:
        return None, amount, None
    leaves = arrives = False
    if filters is not None and filters.envelope_id is not None:
        leaves = row.envelope_id == filters.envelope_id
        arrives = row.to_envelope_id == filters.envelope_id
    elif filters is not None and filters.account_id is not None:
        leaves = row.account_id == filters.account_id
        arrives = row.to_account_id == filters.account_id
    if arrives and not leaves:
        return amount, None, None
    if leaves and not arrives:
        return None, amount, None
    return None, None, amount


def _to_read(row: FinanceTransaction, filters: TransactionFilter | None = None) -> TransactionRead:
    inflow, outflow, transfer = split_direction(row, filters)
    return TransactionRead(
        id=row.id,
        transaction_date=row.transaction_date,
        transaction_type=row.transaction_type,
        status=row.status,
        amount_minor=row.amount_minor,
        title=row.title,
        account_id=row.account_id,
        account_name=row.account.name,
        envelope_id=row.envelope_id,
        envelope_name=row.envelope.name if row.envelope else None,
        to_account_id=row.to_account_id,
        to_account_name=row.to_account.name if row.to_account else None,
        to_envelope_id=row.to_envelope_id,
        to_envelope_name=row.to_envelope.name if row.to_envelope else None,
        category_id=row.category_id,
        category_name=row.category.name if row.category else None,
        necessity=row.necessity,
        justification=row.justification,
        merchant=row.merchant,
        payment_method=row.payment_method,
        is_recurring=row.recurring_id is not None,
        notes=row.notes,
        inflow_minor=inflow,
        outflow_minor=outflow,
        transfer_minor=transfer,
    )


# --- Checks against the database ------------------------------------------------------


def _require(repo: FinanceRepository, transaction_id: int) -> FinanceTransaction:
    row = repo.get(transaction_id)
    if row is None:
        raise NotFoundError("That transaction no longer exists")
    return row


def _require_all(repo: FinanceRepository, ids: Collection[int]) -> list[FinanceTransaction]:
    if not ids:
        raise ValidationError("Select at least one transaction")
    rows = repo.get_many(ids)
    if len(rows) != len(set(ids)):
        raise NotFoundError("Some of those transactions no longer exist")
    return rows


def _check_category(
    repo: FinanceRepository, category_id: int, transaction_type: TransactionType
) -> None:
    category = repo.category(category_id)
    if category is None:
        raise NotFoundError("That category no longer exists")
    if category.category_type is not CATEGORY_TYPE_FOR[transaction_type]:
        raise ValidationError(
            f"“{category.name}” is not a category for this kind of transaction",
            field="category_id",
        )


def _check_references(repo: FinanceRepository, data: TransactionInput) -> TransactionInput:
    """Check ids and account rules, and fill in the category of a card payment."""
    source = _check_place(repo, data.account_id, data.envelope_id)
    from_card = source is AccountType.CREDIT_CARD
    kind = data.transaction_type
    if kind is TransactionType.CREDIT_CARD_SPEND and not from_card:
        raise ValidationError("A card purchase must use a credit card account", field="account_id")
    if kind is TransactionType.EXPENSE and from_card:
        raise ValidationError("Record credit card spending as a card purchase", field="account_id")

    if data.to_account_id is not None:
        target = _check_place(repo, data.to_account_id, data.to_envelope_id)
        to_card = target is AccountType.CREDIT_CARD
        if kind is TransactionType.CARD_SETTLEMENT and (from_card or not to_card):
            raise ValidationError(
                "A bill payment goes from a bank or cash account to a credit card",
                field="to_account_id",
            )
        if kind is TransactionType.TRANSFER and to_card:
            raise ValidationError(
                "Record money sent to a credit card as a bill payment", field="to_account_id"
            )

    if data.category_id is not None:
        _check_category(repo, data.category_id, kind)
    elif kind is TransactionType.CARD_SETTLEMENT:
        bill = repo.system_category(SystemCategory.CARD_BILL)
        if bill is not None:
            return data.model_copy(update={"category_id": bill.id})
    return data


def _check_place(repo: FinanceRepository, account_id: int, envelope_id: int | None) -> AccountType:
    account = repo.account(account_id)
    if account is None:
        raise NotFoundError("That account no longer exists")
    if envelope_id is not None:
        envelope = repo.envelope(envelope_id)
        if envelope is None or envelope.account_id != account_id:
            raise ValidationError(
                f"That envelope does not belong to {account.name}", field="envelope_id"
            )
    return account.account_type


# --- Applying and recording changes ---------------------------------------------------


def _apply(
    repo: FinanceRepository, row: FinanceTransaction, data: TransactionInput, step: _UndoStep
) -> None:
    for name, value in data.model_dump(exclude={"repeats_monthly"}).items():
        setattr(row, name, value)
    if not data.repeats_monthly:
        row.recurring_id = None
    elif row.recurring_id is None:
        row.recurring_id = _link_recurring(repo, data, step)


def _link_recurring(repo: FinanceRepository, data: TransactionInput, step: _UndoStep) -> int:
    """Use the matching monthly commitment, or start one from this transaction."""
    existing = repo.find_recurring(data.title, data.transaction_type, data.account_id)
    if existing is not None:
        return existing.id
    copied = data.model_dump(exclude={"transaction_date", "status", "repeats_monthly"})
    recurring = RecurringTransaction(
        **copied,
        frequency=Frequency.MONTHLY,
        due_day=data.transaction_date.day,
        start_date=data.transaction_date,
    )
    repo.add(recurring)
    repo.session.flush()
    step.created_recurring_id = recurring.id
    return recurring.id


def _snapshot(row: FinanceTransaction) -> Snapshot:
    values = {name: getattr(row, name) for name in _COLUMNS}
    values["tags"] = sorted(tag.id for tag in row.tags)
    return values


def _json(values: Snapshot | None) -> dict[str, Any] | None:
    if values is None:
        return None
    return {
        key: value.isoformat() if isinstance(value, (date, datetime)) else value
        for key, value in values.items()
    }


def _audit(
    repo: FinanceRepository,
    action: AuditAction,
    entity_type: str,
    entity_id: int,
    old: Snapshot | None,
    new: Snapshot | None,
) -> None:
    repo.add(
        AuditLog(
            action=action,
            entity_type=entity_type,
            entity_id=str(entity_id),
            old_values=_json(old),
            new_values=_json(new),
        )
    )


def _record(
    repo: FinanceRepository,
    step: _UndoStep,
    action: AuditAction,
    row_id: int,
    before: Snapshot | None,
    after: Snapshot | None,
) -> None:
    step.changes.append(_Change(row_id, before, after))
    _audit(repo, action, FinanceTransaction.__tablename__, row_id, before, after)


def _comparable(values: Snapshot | None) -> Snapshot | None:
    if values is None:
        return None
    return {key: value for key, value in values.items() if key not in _NOT_COMPARED}


def _revert(repo: FinanceRepository, change: _Change) -> None:
    row = repo.get(change.row_id)
    current = _snapshot(row) if row is not None else None
    if _comparable(current) != _comparable(change.after):
        raise UndoError("This cannot be undone because the transaction has changed since")

    if change.before is None:
        assert row is not None
        repo.delete(row)
    else:
        if row is None:
            row = FinanceTransaction()
            repo.add(row)
        tag_ids = change.before["tags"]
        for name in _COLUMNS:
            setattr(row, name, change.before[name])
        row.tags = repo.tags(tag_ids)
    _audit(
        repo,
        AuditAction.RESTORE,
        FinanceTransaction.__tablename__,
        change.row_id,
        current,
        change.before,
    )
