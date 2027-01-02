"""Repeating commitments: the block of payments at the top of each month."""

from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy.orm import Session, sessionmaker

from app.core.constants import (
    INFLOW_TYPES,
    SPENDING_TYPES,
    AccountType,
    AuditAction,
    DueState,
    TransactionStatus,
    TransactionType,
)
from app.core.date_utils import add_months, month_range
from app.core.exceptions import ConfirmationRequiredError, NotFoundError, ValidationError
from app.database.session import session_scope
from app.models import EssentialNeed, RecurringTransaction
from app.repositories.commitment_repository import CommitmentRepository
from app.repositories.finance_repository import FinanceRepository
from app.schemas.common import validated
from app.schemas.finance import TransactionInput, TransactionLinks, TransactionRead
from app.schemas.planning import CommitmentInput, CommitmentRead, CommitmentsMonth, Reminder
from app.services.audit import column_values, record_audit
from app.services.finance.schedule import due_dates, standing
from app.services.finance.transaction_service import TransactionService, check_references

REMIND_DAYS_AHEAD = 5
_TABLE = RecurringTransaction.__tablename__
_ENTRY_FIELDS = (
    "title",
    "transaction_type",
    "amount_minor",
    "account_id",
    "envelope_id",
    "to_account_id",
    "to_envelope_id",
    "category_id",
    "necessity",
    "justification",
    "merchant",
    "payment_method",
    "notes",
)
_SCHEDULE_FIELDS = ("frequency", "due_day", "start_date", "end_date")
_UNPAID = (DueState.DUE, DueState.PARTLY_PAID, DueState.OVERDUE)


class RecurringService:
    def __init__(self, factory: sessionmaker[Session], transactions: TransactionService) -> None:
        self._factory = factory
        self._transactions = transactions

    # --- Reading ----------------------------------------------------------------------

    def month(self, month: date, *, today: date | None = None) -> CommitmentsMonth:
        """Every commitment and how it stands in the month containing ``month``."""
        today = today or date.today()
        with self._factory() as session:
            repo = CommitmentRepository(session)
            names = _PlaceNames(session)
            payments = repo.recurring_payments(month_range(month))
            rows = []
            for row in repo.outgoings():
                details = _to_input(row)
                rows.append(
                    CommitmentRead(
                        id=row.id,
                        details=details,
                        place=names.describe(details.entry),
                        is_active=row.is_active,
                        standing=standing(
                            _dates(row, month), row.amount_minor, payments.get(row.id, []), today
                        ),
                    )
                )
        active = [row.standing for row in rows if row.is_active]
        return CommitmentsMonth(
            month=month.replace(day=1),
            rows=rows,
            expected_minor=sum(item.expected_minor for item in active),
            paid_minor=sum(item.paid_minor for item in active),
            remaining_minor=sum(item.remaining_minor for item in active),
        )

    def reminders(self, *, today: date | None = None, until: date | None = None) -> list[Reminder]:
        """Unpaid commitments and essentials that are overdue or due by ``until``.

        ``until`` is a few days ahead unless given, and at most the end of next month.
        Last month's are included until something is paid, so a payment due on the 31st
        is not forgotten on the 1st.
        """
        today = today or date.today()
        until = until or today + timedelta(days=REMIND_DAYS_AHEAD)
        months = [add_months(today.replace(day=1), offset) for offset in (-1, 0, 1)]
        found: dict[tuple[str, date], Reminder] = {}
        with self._factory() as session:
            repo = CommitmentRepository(session)
            recurring = {m: repo.recurring_payments(month_range(m)) for m in months}
            essential = {m: repo.essential_payments(month_range(m)) for m in months}
            sources = [
                (row.title, row.amount_minor, row, recurring)
                for row in repo.outgoings()
                if row.is_active
            ]
            sources += [
                (need.name, need.expected_amount_minor, need, essential)
                for need, _category in repo.essentials()
                if need.is_active
            ]
            for name, amount, row, payments in sources:
                for month in months:
                    if month == months[0] and payments[months[1]].get(row.id):
                        continue  # Paid late, in the new month.
                    state = standing(
                        _dates(row, month), amount, payments[month].get(row.id, []), today
                    )
                    if state.state not in _UNPAID or state.due_on is None or state.due_on > until:
                        continue
                    reminder = Reminder(
                        name=name,
                        amount_minor=amount,
                        due_on=state.due_on,
                        is_overdue=state.due_on < today,
                    )
                    # The same thing can be both a commitment and an essential.
                    found.setdefault((name.casefold(), state.due_on), reminder)
        return sorted(found.values(), key=lambda item: (item.due_on, item.name.casefold()))

    # --- Managing ---------------------------------------------------------------------

    def create(self, data: CommitmentInput) -> int:
        with session_scope(self._factory) as session:
            row = RecurringTransaction()
            _apply(session, row, data)
            session.add(row)
            session.flush()
            record_audit(session, AuditAction.CREATE, _TABLE, row.id, None, column_values(row))
            return row.id

    def update(self, recurring_id: int, data: CommitmentInput) -> None:
        with session_scope(self._factory) as session:
            row = _require(session, recurring_id)
            old = column_values(row)
            _apply(session, row, data)
            session.flush()
            record_audit(session, AuditAction.UPDATE, _TABLE, row.id, old, column_values(row))

    def set_active(self, recurring_id: int, active: bool) -> None:
        with session_scope(self._factory) as session:
            row = _require(session, recurring_id)
            old = column_values(row)
            row.is_active = active
            record_audit(session, AuditAction.UPDATE, _TABLE, row.id, old, column_values(row))

    def delete(self, recurring_id: int, *, confirmed: bool = False) -> None:
        with session_scope(self._factory) as session:
            row = _require(session, recurring_id)
            if not confirmed:
                raise ConfirmationRequiredError(
                    f"Delete “{row.title}”? Payments already recorded stay in your transactions."
                )
            record_audit(session, AuditAction.DELETE, _TABLE, row.id, column_values(row), None)
            session.delete(row)

    # --- Paying -----------------------------------------------------------------------

    def pay(
        self,
        recurring_id: int,
        *,
        amount_minor: int,
        paid_on: date,
        account_id: int | None = None,
        envelope_id: int | None = None,
    ) -> TransactionRead:
        """Record the payment, from the usual account unless another is given."""
        changes: dict[str, object] = {"amount_minor": amount_minor, "transaction_date": paid_on}
        if account_id is not None:
            changes |= {"account_id": account_id, "envelope_id": envelope_id}
        return self._record(recurring_id, TransactionStatus.COMPLETED, changes)

    def skip(self, recurring_id: int, month: date) -> TransactionRead:
        """Record ₹0 for a month in which nothing has to be paid."""
        with self._factory() as session:
            row = _require(session, recurring_id)
            dates = _dates(row, month)
        day = dates[0] if dates else month_range(month).start
        return self._record(
            recurring_id,
            TransactionStatus.SKIPPED,
            {"amount_minor": 0, "transaction_date": day},
        )

    def link(self, recurring_id: int, transaction_id: int) -> TransactionRead:
        """Mark as paid with a transaction that is already recorded."""
        return self._transactions.relink(transaction_id, recurring_id=recurring_id)

    def mark_unpaid(self, recurring_id: int, month: date) -> int:
        """Detach the month's payments and remove its skips. Returns how many changed."""
        with self._factory() as session:
            _require(session, recurring_id)
            found = CommitmentRepository(session).recurring_payments(month_range(month))
            payments = found.get(recurring_id, [])
        for payment in payments:
            if payment.status is TransactionStatus.SKIPPED:
                self._transactions.delete([payment.id], confirmed=True)
            else:
                self._transactions.relink(payment.id, recurring_id=None)
        return len(payments)

    def _record(
        self, recurring_id: int, status: TransactionStatus, changes: dict[str, object]
    ) -> TransactionRead:
        with self._factory() as session:
            template = _to_input(_require(session, recurring_id)).entry
        values = template.model_dump() | {"status": status} | changes
        if template.transaction_type in SPENDING_TYPES:
            on_card = {
                account.id
                for account in self._transactions.accounts()
                if account.account_type is AccountType.CREDIT_CARD
            }
            values["transaction_type"] = (
                TransactionType.CREDIT_CARD_SPEND
                if values["account_id"] in on_card
                else TransactionType.EXPENSE
            )
        # Linked explicitly below, so a renamed payment cannot start a second commitment.
        entry = validated(TransactionInput, **values)
        return self._transactions.create(entry, TransactionLinks(recurring_id=recurring_id))


class _PlaceNames:
    """Turns account and envelope ids into words, including closed accounts."""

    def __init__(self, session: Session) -> None:
        self._repo = FinanceRepository(session)

    def _one(self, account_id: int, envelope_id: int | None) -> str:
        account = self._repo.account(account_id)
        name = account.name if account else ""
        envelope = self._repo.envelope(envelope_id) if envelope_id is not None else None
        return f"{name} · {envelope.name}" if envelope else name

    def describe(self, entry: TransactionInput) -> str:
        text = self._one(entry.account_id, entry.envelope_id)
        if entry.to_account_id is not None:
            text += f" → {self._one(entry.to_account_id, entry.to_envelope_id)}"
        return text


def _require(session: Session, recurring_id: int) -> RecurringTransaction:
    row = CommitmentRepository(session).recurring(recurring_id)
    if row is None or row.transaction_type in INFLOW_TYPES:
        raise NotFoundError("That commitment no longer exists")
    return row


def _dates(row: RecurringTransaction | EssentialNeed, month: date) -> list[date]:
    start = row.start_date or row.created_at.date().replace(day=1)
    end = row.end_date if isinstance(row, RecurringTransaction) else None
    return due_dates(month, row.frequency, start, end=end, due_day=row.due_day)


def _to_input(row: RecurringTransaction) -> CommitmentInput:
    # Not validated again: a stored template must stay readable whatever the rules become.
    entry = TransactionInput.model_construct(
        **{name: getattr(row, name) for name in _ENTRY_FIELDS},
        transaction_date=row.start_date,
        status=TransactionStatus.COMPLETED if row.amount_minor else TransactionStatus.SKIPPED,
    )
    return CommitmentInput.model_construct(
        entry=entry, **{name: getattr(row, name) for name in _SCHEDULE_FIELDS}
    )


def _apply(session: Session, row: RecurringTransaction, data: CommitmentInput) -> None:
    if data.entry.transaction_type in INFLOW_TYPES:
        raise ValidationError("A commitment is a payment, not money received")
    entry = check_references(FinanceRepository(session), data.entry)
    for name in _ENTRY_FIELDS:
        setattr(row, name, getattr(entry, name))
    for name in _SCHEDULE_FIELDS:
        setattr(row, name, getattr(data, name))
