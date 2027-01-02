"""Finance services, wired together for the UI."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.orm import Session, sessionmaker

from app.services.finance.budget_service import BudgetService
from app.services.finance.cashflow_service import CashflowService
from app.services.finance.comparison_service import ComparisonService
from app.services.finance.essential_service import EssentialNeedsService
from app.services.finance.expense_service import ExpenseService
from app.services.finance.income_service import IncomeService
from app.services.finance.recurring_service import RecurringService
from app.services.finance.savings_service import SavingsService
from app.services.finance.transaction_service import TransactionService
from app.services.finance.waste_service import WasteAnalysisService


@dataclass(frozen=True, slots=True)
class FinanceServices:
    transactions: TransactionService
    income: IncomeService
    expenses: ExpenseService
    cashflow: CashflowService
    essentials: EssentialNeedsService
    recurring: RecurringService
    budget: BudgetService
    waste: WasteAnalysisService
    savings: SavingsService
    comparison: ComparisonService


def create_finance_services(factory: sessionmaker[Session]) -> FinanceServices:
    transactions = TransactionService(factory)
    expenses = ExpenseService(factory, transactions)
    return FinanceServices(
        transactions=transactions,
        income=IncomeService(factory, transactions),
        expenses=expenses,
        cashflow=CashflowService(factory, transactions),
        essentials=EssentialNeedsService(factory, transactions, expenses),
        recurring=RecurringService(factory, transactions),
        budget=BudgetService(factory),
        waste=WasteAnalysisService(factory, expenses),
        savings=SavingsService(factory, transactions, expenses),
        comparison=ComparisonService(factory),
    )
