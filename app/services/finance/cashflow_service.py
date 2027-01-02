"""Transfers, balances and the totals shown on the finance dashboard."""

from __future__ import annotations

from datetime import date

from sqlalchemy.orm import Session, sessionmaker

from app.core.constants import (
    AccountType,
    CategoryType,
    Justification,
    Necessity,
    SystemCategory,
    TransactionType,
)
from app.core.date_utils import DateRange, add_months
from app.core.exceptions import ValidationError
from app.core.money_utils import percent_of
from app.repositories.finance_repository import FinanceRepository
from app.schemas.common import validated
from app.schemas.finance import (
    AccountRead,
    BalanceSheet,
    CashflowSummary,
    CategoryRead,
    CategoryTotal,
    DashboardData,
    IncomeBreakdown,
    PeriodPoint,
    TransactionInput,
    TransactionRead,
)
from app.services.finance.balances import balance_sheet
from app.services.finance.expense_service import classification_totals
from app.services.finance.income_service import income_breakdown
from app.services.finance.transaction_service import TransactionService

# Longer periods show their spending trend by month.
MAX_DAILY_POINTS = 62
UNCATEGORISED_NAME = "No category"


class CashflowService:
    def __init__(self, factory: sessionmaker[Session], transactions: TransactionService) -> None:
        self._factory = factory
        self._transactions = transactions

    # --- Moving money -----------------------------------------------------------------

    def transfer_categories(self) -> list[CategoryRead]:
        return [
            c for c in self._transactions.categories() if c.category_type is CategoryType.TRANSFER
        ]

    def suggest_transfer_category(self, from_account_id: int, to_account_id: int) -> SystemCategory:
        """The usual category for moving money between these two accounts."""
        if from_account_id == to_account_id:
            return SystemCategory.ENVELOPE_TRANSFER
        match self._account(to_account_id).account_type:
            case AccountType.CREDIT_CARD:
                return SystemCategory.CARD_BILL
            case AccountType.CASH:
                return SystemCategory.CASH_WITHDRAWAL
            case _:
                return SystemCategory.ACCOUNT_TRANSFER

    def prepare_transfer(
        self,
        *,
        from_account_id: int,
        to_account_id: int,
        amount_minor: int,
        moved_on: date,
        from_envelope_id: int | None = None,
        to_envelope_id: int | None = None,
        category_id: int | None = None,
        title: str = "",
        **details: object,
    ) -> TransactionInput:
        """Build a validated transfer, as a bill payment if it goes to a credit card."""
        to_card = self._account(to_account_id).account_type is AccountType.CREDIT_CARD
        categories = self.transfer_categories()
        if category_id is None:
            key = self.suggest_transfer_category(from_account_id, to_account_id)
            category = next((c for c in categories if c.system_key == key), None)
        else:
            category = next((c for c in categories if c.id == category_id), None)
        return validated(
            TransactionInput,
            transaction_type=(
                TransactionType.CARD_SETTLEMENT if to_card else TransactionType.TRANSFER
            ),
            transaction_date=moved_on,
            amount_minor=amount_minor,
            title=title.strip() or (category.name if category else "Transfer"),
            account_id=from_account_id,
            envelope_id=from_envelope_id,
            to_account_id=to_account_id,
            to_envelope_id=to_envelope_id,
            category_id=category.id if category else category_id,
            **details,
        )

    def transfer(self, **entry: object) -> TransactionRead:
        """Save a transfer. Takes the same arguments as :meth:`prepare_transfer`."""
        return self._transactions.create(self.prepare_transfer(**entry))  # type: ignore[arg-type]

    # --- Reporting --------------------------------------------------------------------

    def balances(self, period: DateRange) -> BalanceSheet:
        with self._factory() as session:
            return balance_sheet(FinanceRepository(session), period)

    def summary(self, period: DateRange) -> CashflowSummary:
        with self._factory() as session:
            repo = FinanceRepository(session)
            balances = balance_sheet(repo, period)
            return _summary(repo, period, balances, income_breakdown(repo, period, balances))

    def dashboard(self, period: DateRange, *, today: date | None = None) -> DashboardData:
        with self._factory() as session:
            repo = FinanceRepository(session)
            balances = balance_sheet(repo, period)
            income = income_breakdown(repo, period, balances)
            summary = _summary(repo, period, balances, income)
            days = repo.daily_totals(period)
            shown = _period_to_draw(period, days, today or date.today())
            monthly = _by_month(shown, days)
            is_daily = shown.days <= MAX_DAILY_POINTS
            return DashboardData(
                summary=summary,
                income=income,
                balances=balances,
                monthly=monthly,
                trend=_by_day(shown, days) if is_daily else monthly,
                trend_is_daily=is_daily,
                categories=[
                    CategoryTotal(
                        category_id=category_id,
                        name=name or UNCATEGORISED_NAME,
                        amount_minor=amount,
                        share=percent_of(amount, summary.expenditure_minor),
                    )
                    for category_id, name, amount in repo.spending_by_category(period)
                ],
            )

    def entry_span(self, until: date) -> DateRange | None:
        """From the first entry to the last one up to ``until``, or ``None`` without any."""
        with self._factory() as session:
            return FinanceRepository(session).entry_span(until)

    def daily_spending(self, period: DateRange, category: str | None = None) -> dict[date, int]:
        """Spending on each day that has any, in one category if it is named."""
        with self._factory() as session:
            return FinanceRepository(session).daily_spending(period, category)

    def _account(self, account_id: int) -> AccountRead:
        for account in self._transactions.accounts():
            if account.id == account_id:
                return account
        raise ValidationError("Choose an account", field="account_id")


def _summary(
    repo: FinanceRepository, period: DateRange, balances: BalanceSheet, income: IncomeBreakdown
) -> CashflowSummary:
    spending = classification_totals(repo, period)
    earned, spent = income.earned_minor, spending.total_minor
    essential = spending.by_necessity[Necessity.ESSENTIAL]
    non_essential = spending.by_necessity[Necessity.NON_ESSENTIAL]
    unwanted = spending.by_justification[Justification.UNWANTED]
    refunded = sum(
        amount
        for transaction_type, _key, _recurring, amount in repo.credits_by_category(period)
        if transaction_type is TransactionType.REFUND
    )
    return CashflowSummary(
        income_minor=earned,
        expenditure_minor=spent,
        refunds_minor=refunded,
        essential_minor=essential,
        non_essential_minor=non_essential,
        unclassified_minor=spending.by_necessity[Necessity.UNCLASSIFIED],
        unwanted_minor=unwanted,
        savings_minor=earned - spent,
        savings_rate=percent_of(earned - spent, earned),
        essential_share=percent_of(essential, spent),
        non_essential_share=percent_of(non_essential, spent),
        unwanted_share=percent_of(unwanted, spent),
        total_balance_minor=balances.total_minor,
        available_balance_minor=balances.available_minor,
    )


type DayTotals = list[tuple[date, int, int]]


def _period_to_draw(period: DateRange, days: DayTotals, today: date) -> DateRange:
    """Drop days still to come, and empty years before the first entry of a long period."""
    last = max(today, days[-1][0]) if days else today
    end = max(period.start, min(period.end, last))
    start = period.start
    if (end - start).days > 366:
        first = days[0][0] if days else end
        start = max(start, first.replace(day=1))
    return DateRange(start, end)


def _by_day(shown: DateRange, days: DayTotals) -> list[PeriodPoint]:
    totals = {day: (income, spent) for day, income, spent in days}
    points = []
    for day in shown:
        income, spent = totals.get(day, (0, 0))
        points.append(PeriodPoint(start=day, income_minor=income, expenditure_minor=spent))
    return points


def _by_month(shown: DateRange, days: DayTotals) -> list[PeriodPoint]:
    totals: dict[date, list[int]] = {}
    month = shown.start.replace(day=1)
    while month <= shown.end:
        totals[month] = [0, 0]
        month = add_months(month, 1)
    for day, income, spent in days:
        entry = totals[day.replace(day=1)]
        entry[0] += income
        entry[1] += spent
    return [
        PeriodPoint(start=month, income_minor=income, expenditure_minor=spent)
        for month, (income, spent) in totals.items()
    ]
