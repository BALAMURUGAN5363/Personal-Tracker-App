"""Planned essentials: what must be paid each month, and whether income covers it."""

from __future__ import annotations

from datetime import date

from sqlalchemy.orm import Session, sessionmaker

from app.core.constants import AuditAction, CategoryType, Necessity
from app.core.date_utils import month_range
from app.core.exceptions import ConfirmationRequiredError, NotFoundError, ValidationError
from app.core.money_utils import ratio_of
from app.database.session import session_scope
from app.models import EssentialNeed, FinanceTransaction
from app.repositories.commitment_repository import CommitmentRepository
from app.repositories.finance_repository import FinanceRepository
from app.schemas.finance import TransactionLinks, TransactionRead
from app.schemas.planning import DueStanding, EssentialInput, EssentialRead, EssentialsMonth
from app.services.finance.audit import column_values, record_audit
from app.services.finance.expense_service import ExpenseService
from app.services.finance.schedule import due_dates, standing
from app.services.finance.transaction_service import TransactionService

_TABLE = EssentialNeed.__tablename__


class EssentialNeedsService:
    def __init__(
        self,
        factory: sessionmaker[Session],
        transactions: TransactionService,
        expenses: ExpenseService,
    ) -> None:
        self._factory = factory
        self._transactions = transactions
        self._expenses = expenses

    # --- Reading ----------------------------------------------------------------------

    def month(self, month: date, *, today: date | None = None) -> EssentialsMonth:
        """Every essential and how it stands in the month containing ``month``.

        Totals and the coverage ratio cover the active essentials that fall due then.
        """
        period = month_range(month)
        with self._factory() as session:
            repo = CommitmentRepository(session)
            payments = repo.essential_payments(period)
            rows = [
                _to_read(need, category, _standing(need, month, payments.get(need.id, []), today))
                for need, category in repo.essentials()
            ]
            income = FinanceRepository(session).earned_income(period)
        active = [row for row in rows if row.is_active]
        expected = sum(row.standing.expected_minor for row in active)
        return EssentialsMonth(
            month=period.start,
            rows=rows,
            income_minor=income,
            expected_minor=expected,
            mandatory_minor=sum(r.standing.expected_minor for r in active if r.is_mandatory),
            paid_minor=sum(row.standing.paid_minor for row in active),
            remaining_minor=sum(row.standing.remaining_minor for row in active),
            coverage_ratio=ratio_of(income, expected),
        )

    # --- Managing ---------------------------------------------------------------------

    def create(self, data: EssentialInput) -> int:
        with session_scope(self._factory) as session:
            need = EssentialNeed()
            self._apply(session, need, data)
            session.add(need)
            session.flush()
            new = column_values(need)
            record_audit(session, AuditAction.CREATE, _TABLE, need.id, None, new)
            return need.id

    def update(self, need_id: int, data: EssentialInput) -> None:
        with session_scope(self._factory) as session:
            need = _require(session, need_id)
            old = column_values(need)
            self._apply(session, need, data)
            session.flush()
            record_audit(session, AuditAction.UPDATE, _TABLE, need_id, old, column_values(need))

    def set_active(self, need_id: int, active: bool) -> None:
        with session_scope(self._factory) as session:
            need = _require(session, need_id)
            old = column_values(need)
            need.is_active = active
            record_audit(session, AuditAction.UPDATE, _TABLE, need_id, old, column_values(need))

    def delete(self, need_id: int, *, confirmed: bool = False) -> None:
        with session_scope(self._factory) as session:
            need = _require(session, need_id)
            if not confirmed:
                raise ConfirmationRequiredError(
                    f"Delete “{need.name}”? Payments already recorded stay in your transactions."
                )
            record_audit(session, AuditAction.DELETE, _TABLE, need_id, column_values(need), None)
            session.delete(need)

    # --- Paying -----------------------------------------------------------------------

    def pay(
        self,
        need_id: int,
        *,
        amount_minor: int,
        paid_on: date,
        account_id: int,
        envelope_id: int | None = None,
    ) -> TransactionRead:
        """Record the expense and mark the month it falls in as paid."""
        with self._factory() as session:
            need = _require(session, need_id)
        entry = self._expenses.prepare(
            account_id=account_id,
            envelope_id=envelope_id,
            amount_minor=amount_minor,
            spent_on=paid_on,
            title=need.name,
            category_id=need.category_id,
            necessity=Necessity.ESSENTIAL,
        )
        return self._transactions.create(entry, TransactionLinks(essential_need_id=need_id))

    def link(self, need_id: int, transaction_id: int) -> TransactionRead:
        """Mark as paid with an expense that is already recorded."""
        return self._transactions.relink(transaction_id, essential_need_id=need_id)

    def mark_unpaid(self, need_id: int, month: date) -> int:
        """Detach the month's payments, which stay in the ledger. Returns how many."""
        with self._factory() as session:
            _require(session, need_id)
            payments = CommitmentRepository(session).essential_payments(month_range(month))
            ids = [row.id for row in payments.get(need_id, [])]
        for transaction_id in ids:
            self._transactions.relink(transaction_id, essential_need_id=None)
        return len(ids)

    # --- Helpers ----------------------------------------------------------------------

    @staticmethod
    def _apply(session: Session, need: EssentialNeed, data: EssentialInput) -> None:
        same_name = CommitmentRepository(session).essential_named(data.name)
        if same_name is not None and same_name is not need:
            raise ValidationError(f"There is already an essential called “{data.name}”")
        if data.category_id is not None:
            category = FinanceRepository(session).category(data.category_id)
            if category is None or category.category_type is not CategoryType.EXPENSE:
                raise ValidationError("Choose an expense category", field="category_id")
        for name, value in data.model_dump().items():
            setattr(need, name, value)


def _require(session: Session, need_id: int) -> EssentialNeed:
    need = CommitmentRepository(session).essential(need_id)
    if need is None:
        raise NotFoundError("That essential no longer exists")
    return need


def _start(need: EssentialNeed) -> date:
    return need.start_date or need.created_at.date().replace(day=1)


def _standing(
    need: EssentialNeed, month: date, payments: list[FinanceTransaction], today: date | None
) -> DueStanding:
    dates = due_dates(month, need.frequency, _start(need), end=None, due_day=need.due_day)
    return standing(dates, need.expected_amount_minor, payments, today or date.today())


def _to_read(need: EssentialNeed, category: str | None, state: DueStanding) -> EssentialRead:
    return EssentialRead(
        id=need.id,
        name=need.name,
        category_id=need.category_id,
        category_name=category,
        priority=need.priority,
        expected_amount_minor=need.expected_amount_minor,
        frequency=need.frequency,
        due_day=need.due_day,
        start_date=_start(need),
        is_mandatory=need.is_mandatory,
        is_active=need.is_active,
        notes=need.notes,
        standing=state,
    )
