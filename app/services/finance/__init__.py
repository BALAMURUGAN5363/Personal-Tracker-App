"""Finance services, wired together for the UI."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.orm import Session, sessionmaker

from app.services.finance.cashflow_service import CashflowService
from app.services.finance.expense_service import ExpenseService
from app.services.finance.income_service import IncomeService
from app.services.finance.transaction_service import TransactionService


@dataclass(frozen=True, slots=True)
class FinanceServices:
    transactions: TransactionService
    income: IncomeService
    expenses: ExpenseService
    cashflow: CashflowService


def create_finance_services(factory: sessionmaker[Session]) -> FinanceServices:
    transactions = TransactionService(factory)
    return FinanceServices(
        transactions=transactions,
        income=IncomeService(factory, transactions),
        expenses=ExpenseService(factory, transactions),
        cashflow=CashflowService(factory, transactions),
    )
