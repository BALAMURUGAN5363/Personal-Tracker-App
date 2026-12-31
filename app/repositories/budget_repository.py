"""Queries for allocation profiles and monthly budgets. Callers own the session."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.core.constants import BudgetBucket, TransactionStatus, TransactionType
from app.models import AllocationProfile, Envelope, FinanceTransaction, MonthlyBudget


class BudgetRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def profiles(self) -> Sequence[AllocationProfile]:
        return self.session.scalars(
            select(AllocationProfile)
            .options(selectinload(AllocationProfile.rules))
            .order_by(AllocationProfile.id)
        ).all()

    def profile(self, profile_id: int) -> AllocationProfile | None:
        return self.session.get(AllocationProfile, profile_id)

    def active_profile(self) -> AllocationProfile | None:
        return self.session.scalars(select(AllocationProfile).filter_by(is_active=True)).first()

    def profile_named(self, name: str) -> AllocationProfile | None:
        return self.session.scalars(
            select(AllocationProfile)
            .where(func.lower(AllocationProfile.name) == name.lower())
            .limit(1)
        ).first()

    def budget(self, month: date) -> Sequence[MonthlyBudget]:
        return self.session.scalars(
            select(MonthlyBudget)
            .filter_by(year=month.year, month=month.month)
            .order_by(MonthlyBudget.id)
        ).all()

    def budgeted_months(self) -> set[date]:
        query = select(MonthlyBudget.year, MonthlyBudget.month).distinct()
        return {date(year, month, 1) for year, month in self.session.execute(query)}

    def months_with_activity(self, before: date) -> list[date]:
        """First days of the months, before the given day, that have income or payments."""
        month = func.strftime("%Y-%m", FinanceTransaction.transaction_date)
        query = (
            select(month)
            .where(
                FinanceTransaction.status == TransactionStatus.COMPLETED,
                FinanceTransaction.transaction_type != TransactionType.REFUND,
                FinanceTransaction.transaction_date < before,
            )
            .distinct()
            .order_by(month)
        )
        return [date.fromisoformat(f"{text}-01") for text in self.session.scalars(query)]

    def envelope_buckets(self) -> dict[int, BudgetBucket]:
        """Includes envelopes no longer in use, which past spending still belongs to."""
        return {
            row[0]: row[1] for row in self.session.execute(select(Envelope.id, Envelope.bucket))
        }
