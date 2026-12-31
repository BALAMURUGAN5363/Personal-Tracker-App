"""Spending, its two-way classification, and the credit card ledger.

A card purchase is spending on the day it is made. Paying the card bill later only moves
money from the bank to the card, so it is never counted a second time.
"""

from __future__ import annotations

from collections.abc import Collection
from datetime import date

from sqlalchemy.orm import Session, sessionmaker

from app.core.constants import (
    AccountType,
    CategoryType,
    Justification,
    Necessity,
    PaymentMethod,
    TransactionType,
)
from app.core.date_utils import DateRange
from app.core.exceptions import ValidationError
from app.repositories.finance_repository import FinanceRepository
from app.schemas.common import validated
from app.schemas.finance import (
    AccountRead,
    BulkEdit,
    CardStatement,
    CategoryRead,
    ClassificationTotals,
    TransactionInput,
    TransactionRead,
)
from app.services.finance.balances import balance_sheet
from app.services.finance.transaction_service import TransactionService


class ExpenseService:
    def __init__(self, factory: sessionmaker[Session], transactions: TransactionService) -> None:
        self._factory = factory
        self._transactions = transactions

    def categories(self) -> list[CategoryRead]:
        return [
            c for c in self._transactions.categories() if c.category_type is CategoryType.EXPENSE
        ]

    def prepare(
        self,
        *,
        account_id: int,
        amount_minor: int,
        spent_on: date,
        title: str = "",
        category_id: int | None = None,
        necessity: Necessity | None = None,
        justification: Justification = Justification.NEEDS_REVIEW,
        payment_method: PaymentMethod | None = None,
        **details: object,
    ) -> TransactionInput:
        """Build a validated entry, as a card purchase if the account is a credit card.

        Necessity defaults to the category's usual one. ``details`` are other
        :class:`TransactionInput` fields, such as ``merchant``.
        """
        category = next((c for c in self.categories() if c.id == category_id), None)
        on_card = self._account(account_id).account_type is AccountType.CREDIT_CARD
        if necessity is None:
            necessity = category.default_necessity if category else Necessity.UNCLASSIFIED
        return validated(
            TransactionInput,
            transaction_type=(
                TransactionType.CREDIT_CARD_SPEND if on_card else TransactionType.EXPENSE
            ),
            transaction_date=spent_on,
            amount_minor=amount_minor,
            title=title.strip() or (category.name if category else ""),
            account_id=account_id,
            category_id=category_id,
            necessity=necessity,
            justification=justification,
            payment_method=PaymentMethod.CREDIT_CARD if on_card else payment_method,
            **details,
        )

    def record(self, **entry: object) -> TransactionRead:
        """Save an expense. Takes the same arguments as :meth:`prepare`."""
        return self._transactions.create(self.prepare(**entry))  # type: ignore[arg-type]

    def settle_card(
        self,
        *,
        from_account_id: int,
        card_account_id: int,
        amount_minor: int,
        paid_on: date,
        envelope_id: int | None = None,
        title: str = "Credit Card Bill",
        notes: str | None = None,
    ) -> TransactionRead:
        """Record a credit card bill payment."""
        return self._transactions.create(
            validated(
                TransactionInput,
                transaction_type=TransactionType.CARD_SETTLEMENT,
                transaction_date=paid_on,
                amount_minor=amount_minor,
                title=title,
                account_id=from_account_id,
                envelope_id=envelope_id,
                to_account_id=card_account_id,
                notes=notes,
            )
        )

    def classify(
        self,
        transaction_ids: Collection[int],
        *,
        necessity: Necessity | None = None,
        justification: Justification | None = None,
    ) -> int:
        """Set either dimension, leaving the other exactly as it is."""
        edit = validated(BulkEdit, necessity=necessity, justification=justification)
        return self._transactions.bulk_edit(transaction_ids, edit)

    def classification_totals(self, period: DateRange) -> ClassificationTotals:
        with self._factory() as session:
            return classification_totals(FinanceRepository(session), period)

    def card_statement(self, card_account_id: int, period: DateRange) -> CardStatement:
        """Purchases against payments for one card."""
        if self._account(card_account_id).account_type is not AccountType.CREDIT_CARD:
            raise ValidationError("Choose a credit card account", field="account_id")
        purchases = refunds = payments = other = 0
        with self._factory() as session:
            repo = FinanceRepository(session)
            for flow in repo.flows(start=period.start, end=period.end):
                if flow.to_account_id == card_account_id:
                    payments += flow.amount_minor
                elif flow.account_id != card_account_id:
                    continue
                elif flow.transaction_type is TransactionType.CREDIT_CARD_SPEND:
                    purchases += flow.amount_minor
                elif flow.transaction_type is TransactionType.REFUND:
                    refunds += flow.amount_minor
                elif flow.transaction_type is TransactionType.INCOME:
                    other -= flow.amount_minor  # Cashback paid onto the card.
                else:
                    other += flow.amount_minor  # Cash taken out on the card.
            balance = next(
                account
                for account in balance_sheet(repo, period).accounts
                if account.account_id == card_account_id
            )
        return CardStatement(
            opening_owed_minor=-balance.opening_minor,
            purchases_minor=purchases,
            refunds_minor=refunds,
            payments_minor=payments,
            other_minor=other,
            closing_owed_minor=-balance.closing_minor,
        )

    def _account(self, account_id: int) -> AccountRead:
        for account in self._transactions.accounts():
            if account.id == account_id:
                return account
        raise ValidationError("Choose an account", field="account_id")


def classification_totals(repo: FinanceRepository, period: DateRange) -> ClassificationTotals:
    by_necessity = dict.fromkeys(Necessity, 0)
    by_justification = dict.fromkeys(Justification, 0)
    for necessity, justification, amount in repo.spending_by_class(period):
        by_necessity[necessity] += amount
        by_justification[justification] += amount
    return ClassificationTotals(
        total_minor=sum(by_necessity.values()),
        by_necessity=by_necessity,
        by_justification=by_justification,
    )
