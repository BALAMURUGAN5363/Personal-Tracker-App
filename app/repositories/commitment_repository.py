"""Queries for essentials, repeating commitments and goals. Callers own the session."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence

from sqlalchemy import func, select
from sqlalchemy.orm import InstrumentedAttribute, Session, joinedload, selectinload

from app.core.constants import (
    INFLOW_TYPES,
    TransactionStatus,
)
from app.core.date_utils import DateRange
from app.models import (
    EssentialNeed,
    FinanceCategory,
    FinanceTransaction,
    FinancialGoal,
    GoalContribution,
    RecurringTransaction,
)

_T = FinanceTransaction
type PaymentsById = dict[int, list[FinanceTransaction]]


class CommitmentRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    # --- Essentials -------------------------------------------------------------------

    def essentials(self) -> Sequence[tuple[EssentialNeed, str | None]]:
        """Every need with its category name, most critical first."""
        query = (
            select(EssentialNeed, FinanceCategory.name)
            .outerjoin(FinanceCategory, EssentialNeed.category_id == FinanceCategory.id)
            .order_by(EssentialNeed.priority, EssentialNeed.due_day, EssentialNeed.name)
        )
        return [(row[0], row[1]) for row in self.session.execute(query)]

    def essential(self, need_id: int) -> EssentialNeed | None:
        return self.session.get(EssentialNeed, need_id)

    def essential_named(self, name: str) -> EssentialNeed | None:
        return self.session.scalars(
            select(EssentialNeed).where(func.lower(EssentialNeed.name) == name.lower()).limit(1)
        ).one_or_none()

    def essential_payments(self, period: DateRange) -> PaymentsById:
        return self._payments(_T.essential_need_id, period)

    # --- Repeating commitments --------------------------------------------------------

    def outgoings(self) -> Sequence[RecurringTransaction]:
        """Repeating payments. Repeating income is not something to pay."""
        return self.session.scalars(
            select(RecurringTransaction)
            .where(RecurringTransaction.transaction_type.not_in(INFLOW_TYPES))
            .order_by(RecurringTransaction.due_day, RecurringTransaction.title)
        ).all()

    def recurring(self, recurring_id: int) -> RecurringTransaction | None:
        return self.session.get(RecurringTransaction, recurring_id)

    def recurring_payments(self, period: DateRange) -> PaymentsById:
        return self._payments(_T.recurring_id, period)

    def _payments(self, link: InstrumentedAttribute[int | None], period: DateRange) -> PaymentsById:
        rows = self.session.scalars(
            select(_T)
            .where(
                link.is_not(None),
                _T.status != TransactionStatus.PENDING,
                _T.transaction_type.not_in(INFLOW_TYPES),
                _T.transaction_date.between(period.start, period.end),
            )
            .order_by(_T.transaction_date, _T.id)
        )
        found: PaymentsById = defaultdict(list)
        for row in rows:
            found[getattr(row, link.key)].append(row)
        return found

    def outgoing_transactions(self, period: DateRange) -> Sequence[FinanceTransaction]:
        """Completed payments that could belong to a commitment, newest first."""
        return self.session.scalars(
            select(_T)
            .where(
                _T.status == TransactionStatus.COMPLETED,
                _T.transaction_type.not_in(INFLOW_TYPES),
                _T.transaction_date.between(period.start, period.end),
            )
            .options(selectinload(_T.goal_payments), joinedload(_T.account))
            .order_by(_T.transaction_date.desc(), _T.id.desc())
        ).all()

    # --- Goals ------------------------------------------------------------------------

    def goals(self) -> Sequence[FinancialGoal]:
        return self.session.scalars(
            select(FinancialGoal)
            .options(selectinload(FinancialGoal.contributions))
            .order_by(
                FinancialGoal.target_date.is_(None), FinancialGoal.target_date, FinancialGoal.name
            )
        ).all()

    def goal(self, goal_id: int) -> FinancialGoal | None:
        return self.session.get(FinancialGoal, goal_id)

    def contribution(self, contribution_id: int) -> GoalContribution | None:
        return self.session.get(GoalContribution, contribution_id)
