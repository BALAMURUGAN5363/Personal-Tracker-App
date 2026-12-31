"""Finance DTOs. Every ``*_minor`` field is integer paise."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Annotated, Self

from pydantic import BeforeValidator, Field, StringConstraints, model_validator

from app.core.constants import (
    INFLOW_TYPES,
    MOVEMENT_TYPES,
    SPENDING_TYPES,
    AccountType,
    BudgetBucket,
    CategoryType,
    Justification,
    Necessity,
    PaymentMethod,
    TransactionStatus,
    TransactionType,
)
from app.schemas.common import BalanceAmount, EntryAmount, RequiredText, Schema, blank_to_none

OptionalText = Annotated[
    Annotated[str, StringConstraints(strip_whitespace=True, max_length=120)] | None,
    BeforeValidator(blank_to_none),
]
Notes = Annotated[
    Annotated[str, StringConstraints(strip_whitespace=True, max_length=2_000)] | None,
    BeforeValidator(blank_to_none),
]
Tag = Annotated[str, StringConstraints(strip_whitespace=True, to_lower=True, max_length=50)]


# --- What the user enters -------------------------------------------------------------


class TransactionInput(Schema):
    """Everything needed to create or replace one transaction."""

    transaction_date: date
    transaction_type: TransactionType
    amount_minor: EntryAmount
    title: RequiredText
    account_id: int
    envelope_id: int | None = None
    to_account_id: int | None = None
    to_envelope_id: int | None = None
    category_id: int | None = None
    necessity: Necessity = Necessity.UNCLASSIFIED
    justification: Justification = Justification.NEEDS_REVIEW
    merchant: OptionalText = None
    payment_method: PaymentMethod | None = None
    status: TransactionStatus = TransactionStatus.COMPLETED
    repeats_monthly: bool = False
    notes: Notes = None
    tags: tuple[Tag, ...] | None = Field(default=None, description="None leaves them as they are.")

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.amount_minor == 0 and self.status is not TransactionStatus.SKIPPED:
            raise ValueError("Amount must be greater than zero")
        if self.transaction_type in MOVEMENT_TYPES:
            if self.to_account_id is None:
                raise ValueError("Choose the account the money goes to")
            if (self.account_id, self.envelope_id) == (self.to_account_id, self.to_envelope_id):
                raise ValueError("Choose two different places to move money between")
        elif self.to_account_id is not None or self.to_envelope_id is not None:
            raise ValueError("Only transfers have a destination account")
        if self.transaction_type not in SPENDING_TYPES and (
            self.necessity is not Necessity.UNCLASSIFIED
            or self.justification is not Justification.NEEDS_REVIEW
        ):
            raise ValueError("Only expenses can be classified")
        return self


class TransactionLinks(Schema):
    """What a payment is for. ``None`` means nothing of that kind."""

    recurring_id: int | None = None
    essential_need_id: int | None = None
    goal_id: int | None = None


class BulkEdit(Schema):
    """Changes for many transactions at once. ``None`` leaves a field as it is."""

    category_id: int | None = None
    necessity: Necessity | None = None
    justification: Justification | None = None

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.category_id is self.necessity is self.justification is None:
            raise ValueError("Choose a category or classification to apply")
        return self


class TransactionFilter(Schema):
    """Search conditions. All that are set must match."""

    text: OptionalText = Field(default=None, description="Matches the title or the merchant.")
    title: OptionalText = None
    merchant: OptionalText = None
    date_from: date | None = None
    date_to: date | None = None
    transaction_type: TransactionType | None = None
    category_id: int | None = None
    account_id: int | None = Field(default=None, description="Either side of a transfer.")
    envelope_id: int | None = Field(default=None, description="Either side of a transfer.")
    necessity: Necessity | None = None
    justification: Justification | None = None
    payment_method: PaymentMethod | None = None
    min_amount_minor: EntryAmount | None = None
    max_amount_minor: EntryAmount | None = None
    is_recurring: bool | None = None

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.date_from and self.date_to and self.date_from > self.date_to:
            raise ValueError("Start date must be on or before the end date")
        if (
            self.min_amount_minor is not None
            and self.max_amount_minor is not None
            and self.min_amount_minor > self.max_amount_minor
        ):
            raise ValueError("Minimum amount must not be more than the maximum")
        return self


class OpeningBalance(Schema):
    """What an account, or one of its envelopes, held when tracking began."""

    account_id: int
    envelope_id: int | None = None
    amount_minor: BalanceAmount


# --- What the services return ---------------------------------------------------------


class EnvelopeRead(Schema):
    id: int
    account_id: int
    name: str
    bucket: BudgetBucket
    opening_balance_minor: int


class AccountRead(Schema):
    id: int
    name: str
    account_type: AccountType
    include_in_total: bool
    opening_balance_minor: int
    opening_balance_date: date | None
    envelopes: list[EnvelopeRead]


class CategoryRead(Schema):
    id: int
    name: str
    category_type: CategoryType
    system_key: str | None
    default_necessity: Necessity


class TransactionRead(Schema):
    """A saved transaction, with the names a table needs.

    ``inflow``, ``outflow`` and ``transfer`` hold the amount in exactly one place. A
    transfer counts as an inflow or outflow only when looking at one side of it.
    """

    id: int
    transaction_date: date
    transaction_type: TransactionType
    status: TransactionStatus
    amount_minor: int
    title: str
    account_id: int
    account_name: str
    envelope_id: int | None
    envelope_name: str | None
    to_account_id: int | None
    to_account_name: str | None
    to_envelope_id: int | None
    to_envelope_name: str | None
    category_id: int | None
    category_name: str | None
    necessity: Necessity
    justification: Justification
    merchant: str | None
    payment_method: PaymentMethod | None
    is_recurring: bool
    notes: str | None
    tags: tuple[str, ...] = ()
    inflow_minor: int | None = None
    outflow_minor: int | None = None
    transfer_minor: int | None = None

    @property
    def is_spending(self) -> bool:
        return self.transaction_type in SPENDING_TYPES

    @property
    def is_inflow(self) -> bool:
        return self.transaction_type in INFLOW_TYPES


class TransactionPage(Schema):
    """Part of a search result, with totals for the whole result.

    Totals leave out pending and skipped entries, as every other total does.
    """

    rows: list[TransactionRead]
    total_count: int
    inflow_minor: int
    outflow_minor: int
    transfer_minor: int


class IncomeBreakdown(Schema):
    """Earned income, kept apart from money that only looks like income."""

    salary_minor: int
    bonus_minor: int
    other_minor: int
    earned_minor: int
    recurring_minor: int
    variable_minor: int
    refunds_minor: int
    reimbursements_minor: int
    allowances_minor: int
    last_month_balance_minor: int


class ClassificationTotals(Schema):
    """Spending split two independent ways; each way adds up to ``total_minor``."""

    total_minor: int
    by_necessity: dict[Necessity, int]
    by_justification: dict[Justification, int]


class CardStatement(Schema):
    """Credit card activity. Amounts owed are positive; a negative one is in credit."""

    opening_owed_minor: int
    purchases_minor: int
    refunds_minor: int
    payments_minor: int
    other_minor: int
    closing_owed_minor: int


class EnvelopeBalance(Schema):
    """``envelope_id`` is ``None`` for the part of an account not in any envelope."""

    envelope_id: int | None
    name: str
    bucket: BudgetBucket | None
    opening_minor: int
    credit_minor: int
    debit_minor: int
    spend_minor: int
    closing_minor: int


class AccountBalance(Schema):
    """One account over a period.

    ``credit`` and ``debit`` include transfers with other accounts but not between the
    account's own envelopes. ``spend`` is expenses only.
    """

    account_id: int
    name: str
    account_type: AccountType
    include_in_total: bool
    opening_minor: int
    credit_minor: int
    debit_minor: int
    spend_minor: int
    closing_minor: int
    envelopes: list[EnvelopeBalance]


class BalanceSheet(Schema):
    accounts: list[AccountBalance]
    total_minor: int = Field(description="Total Balance in 3 Accounts.")
    available_minor: int = Field(description="That total plus cash, less what cards are owed.")


class CashflowSummary(Schema):
    income_minor: int
    expenditure_minor: int
    refunds_minor: int = Field(description="Refunds, reimbursements and allowances received.")
    essential_minor: int
    non_essential_minor: int
    unclassified_minor: int
    unwanted_minor: int
    savings_minor: int
    savings_rate: Decimal | None
    essential_share: Decimal | None
    non_essential_share: Decimal | None
    unwanted_share: Decimal | None
    total_balance_minor: int
    available_balance_minor: int


class PeriodPoint(Schema):
    """Totals for one day or month."""

    start: date
    income_minor: int
    expenditure_minor: int


class CategoryTotal(Schema):
    category_id: int | None
    name: str
    amount_minor: int
    share: Decimal | None


class DashboardData(Schema):
    """Everything the finance dashboard draws, read in one transaction."""

    summary: CashflowSummary
    income: IncomeBreakdown
    balances: BalanceSheet
    monthly: list[PeriodPoint]
    trend: list[PeriodPoint]
    trend_is_daily: bool
    categories: list[CategoryTotal]
