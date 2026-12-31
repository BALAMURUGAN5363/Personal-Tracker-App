"""Earned income, and the credits that must never be counted as income."""

from __future__ import annotations

from datetime import date

from sqlalchemy.orm import Session, sessionmaker

from app.core.constants import (
    CategoryType,
    SystemCategory,
    TransactionType,
)
from app.core.date_utils import DateRange
from app.core.exceptions import ValidationError
from app.repositories.finance_repository import FinanceRepository
from app.schemas.common import validated
from app.schemas.finance import (
    BalanceSheet,
    CategoryRead,
    IncomeBreakdown,
    TransactionInput,
    TransactionRead,
)
from app.services.finance.balances import balance_sheet
from app.services.finance.transaction_service import TransactionService

_TYPE_FOR_CATEGORY = {
    CategoryType.INCOME: TransactionType.INCOME,
    CategoryType.REFUND: TransactionType.REFUND,
}


class IncomeService:
    def __init__(self, factory: sessionmaker[Session], transactions: TransactionService) -> None:
        self._factory = factory
        self._transactions = transactions

    def categories(self) -> list[CategoryRead]:
        """Earned income categories first, then refunds, reimbursements and allowances."""
        found = [
            c for c in self._transactions.categories() if c.category_type in _TYPE_FOR_CATEGORY
        ]
        return sorted(found, key=lambda c: c.category_type is not CategoryType.INCOME)

    def prepare(
        self,
        *,
        category_id: int,
        account_id: int,
        amount_minor: int,
        received_on: date,
        title: str = "",
        envelope_id: int | None = None,
        repeats_monthly: bool = False,
        **details: object,
    ) -> TransactionInput:
        """Build a validated entry. The category decides whether it counts as income.

        ``details`` are other :class:`TransactionInput` fields, such as ``notes``.
        """
        category = next((c for c in self.categories() if c.id == category_id), None)
        if category is None:
            raise ValidationError("Choose what kind of money this is", field="category_id")
        return validated(
            TransactionInput,
            transaction_type=_TYPE_FOR_CATEGORY[category.category_type],
            transaction_date=received_on,
            amount_minor=amount_minor,
            title=title.strip() or category.name,
            account_id=account_id,
            envelope_id=envelope_id,
            category_id=category_id,
            repeats_monthly=repeats_monthly,
            **details,
        )

    def record(self, **entry: object) -> TransactionRead:
        """Save money received. Takes the same arguments as :meth:`prepare`."""
        return self._transactions.create(self.prepare(**entry))  # type: ignore[arg-type]

    def breakdown(self, period: DateRange) -> IncomeBreakdown:
        with self._factory() as session:
            repo = FinanceRepository(session)
            return income_breakdown(repo, period, balance_sheet(repo, period))


def income_breakdown(
    repo: FinanceRepository, period: DateRange, balances: BalanceSheet
) -> IncomeBreakdown:
    salary = bonus = earned = recurring = 0
    refunds = reimbursements = allowances = 0
    for transaction_type, key, is_recurring, amount in repo.credits_by_category(period):
        if transaction_type is TransactionType.INCOME:
            earned += amount
            recurring += amount if is_recurring else 0
            salary += amount if key == SystemCategory.SALARY else 0
            bonus += amount if key == SystemCategory.BONUS else 0
        elif key in (SystemCategory.ALLOWANCE_RECEIVED, SystemCategory.ALLOWANCE_TRANSFER):
            allowances += amount
        elif key == SystemCategory.REIMBURSEMENT:
            reimbursements += amount
        elif transaction_type is TransactionType.REFUND:
            refunds += amount
    return IncomeBreakdown(
        salary_minor=salary,
        bonus_minor=bonus,
        other_minor=earned - salary - bonus,
        earned_minor=earned,
        recurring_minor=recurring,
        variable_minor=earned - recurring,
        refunds_minor=refunds,
        reimbursements_minor=reimbursements,
        allowances_minor=allowances,
        last_month_balance_minor=sum(
            account.opening_minor for account in balances.accounts if account.include_in_total
        ),
    )
