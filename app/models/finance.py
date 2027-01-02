"""Finance tables. Every ``*_minor`` column is integer paise."""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import (
    JSON,
    CheckConstraint,
    Column,
    ForeignKey,
    Index,
    String,
    Table,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.constants import (
    CURRENCY_CODE,
    AccountType,
    BudgetBucket,
    CategoryType,
    FinancialGoalType,
    Frequency,
    GoalStatus,
    Justification,
    Necessity,
    PaymentMethod,
    Priority,
    TransactionStatus,
    TransactionType,
)
from app.database.base import Base, IntPk, Minor, TimestampMixin, enum_type

# Money moving between the user's own accounts needs a destination; nothing else has one.
_DESTINATION_RULE = (
    "(transaction_type IN ('transfer', 'card_settlement')) = (to_account_id IS NOT NULL)"
)
_NOT_TO_ITSELF = (
    "to_account_id IS NULL OR account_id != to_account_id "
    "OR COALESCE(envelope_id, 0) != COALESCE(to_envelope_id, 0)"
)
_TO_ENVELOPE_RULE = "to_envelope_id IS NULL OR to_account_id IS NOT NULL"


class Account(TimestampMixin, Base):
    """A bank account, credit card or cash balance."""

    __tablename__ = "accounts"

    id: Mapped[IntPk]
    name: Mapped[str] = mapped_column(String(80), unique=True)
    account_type: Mapped[AccountType] = mapped_column(enum_type(AccountType, "account_type"))
    currency: Mapped[str] = mapped_column(String(3), default=CURRENCY_CODE)
    opening_balance_minor: Mapped[Minor] = mapped_column(
        default=0,
        doc="Excludes envelopes, which have their own. Negative means owed on a credit card.",
    )
    opening_balance_date: Mapped[date | None] = mapped_column(
        doc="Balances were true at the start of this day, for the account and its envelopes."
    )
    include_in_total: Mapped[bool] = mapped_column(
        default=True, doc="Counts towards 'Total Balance in 3 Accounts'."
    )
    is_active: Mapped[bool] = mapped_column(default=True)
    sort_order: Mapped[int] = mapped_column(default=0)
    notes: Mapped[str | None] = mapped_column(Text)

    envelopes: Mapped[list[Envelope]] = relationship(
        back_populates="account", order_by="Envelope.sort_order"
    )


class Envelope(TimestampMixin, Base):
    """A tracked share of one account, such as Family Expenses within ICICI."""

    __tablename__ = "envelopes"
    __table_args__ = (UniqueConstraint("account_id", "name"),)

    id: Mapped[IntPk]
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"))
    name: Mapped[str] = mapped_column(String(80))
    bucket: Mapped[BudgetBucket] = mapped_column(enum_type(BudgetBucket, "bucket"))
    opening_balance_minor: Mapped[Minor] = mapped_column(default=0)
    is_active: Mapped[bool] = mapped_column(default=True)
    sort_order: Mapped[int] = mapped_column(default=0)

    account: Mapped[Account] = relationship(back_populates="envelopes")


class FinanceCategory(TimestampMixin, Base):
    __tablename__ = "finance_categories"
    __table_args__ = (UniqueConstraint("category_type", "name"),)

    id: Mapped[IntPk]
    name: Mapped[str] = mapped_column(String(80))
    category_type: Mapped[CategoryType] = mapped_column(enum_type(CategoryType, "category_type"))
    system_key: Mapped[str | None] = mapped_column(
        String(40), unique=True, index=True, doc="A SystemCategory value, if the app relies on it."
    )
    parent_id: Mapped[int | None] = mapped_column(ForeignKey("finance_categories.id"), index=True)
    default_necessity: Mapped[Necessity] = mapped_column(
        enum_type(Necessity, "default_necessity"), default=Necessity.UNCLASSIFIED
    )
    is_system: Mapped[bool] = mapped_column(default=False)
    is_active: Mapped[bool] = mapped_column(default=True)
    sort_order: Mapped[int] = mapped_column(default=0)


transaction_tag_map = Table(
    "transaction_tag_map",
    Base.metadata,
    Column(
        "transaction_id",
        ForeignKey("finance_transactions.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column(
        "tag_id",
        ForeignKey("transaction_tags.id", ondelete="CASCADE"),
        primary_key=True,
        index=True,
    ),
)


class TransactionTag(Base):
    __tablename__ = "transaction_tags"

    id: Mapped[IntPk]
    name: Mapped[str] = mapped_column(String(50), unique=True)


class RecurringTransaction(TimestampMixin, Base):
    """A template for a repeating commitment such as a recharge, premium or loan due."""

    __tablename__ = "recurring_transactions"
    __table_args__ = (
        CheckConstraint("amount_minor >= 0", name="amount_not_negative"),
        CheckConstraint("due_day BETWEEN 1 AND 31", name="due_day_valid"),
        CheckConstraint("end_date IS NULL OR end_date >= start_date", name="dates_ordered"),
        CheckConstraint(_DESTINATION_RULE, name="destination_matches_type"),
        CheckConstraint(_NOT_TO_ITSELF, name="not_to_itself"),
        CheckConstraint(_TO_ENVELOPE_RULE, name="to_envelope_needs_account"),
    )

    id: Mapped[IntPk]
    title: Mapped[str] = mapped_column(String(120))
    transaction_type: Mapped[TransactionType] = mapped_column(
        enum_type(TransactionType, "transaction_type")
    )
    amount_minor: Mapped[Minor]
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"))
    envelope_id: Mapped[int | None] = mapped_column(ForeignKey("envelopes.id"))
    to_account_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id"))
    to_envelope_id: Mapped[int | None] = mapped_column(ForeignKey("envelopes.id"))
    category_id: Mapped[int | None] = mapped_column(ForeignKey("finance_categories.id"))
    necessity: Mapped[Necessity] = mapped_column(
        enum_type(Necessity, "necessity"), default=Necessity.UNCLASSIFIED
    )
    justification: Mapped[Justification] = mapped_column(
        enum_type(Justification, "justification"), default=Justification.NEEDS_REVIEW
    )
    merchant: Mapped[str | None] = mapped_column(String(120))
    payment_method: Mapped[PaymentMethod | None] = mapped_column(
        enum_type(PaymentMethod, "payment_method")
    )
    frequency: Mapped[Frequency] = mapped_column(
        enum_type(Frequency, "frequency"), default=Frequency.MONTHLY
    )
    due_day: Mapped[int | None]
    start_date: Mapped[date]
    end_date: Mapped[date | None]
    is_active: Mapped[bool] = mapped_column(default=True)
    notes: Mapped[str | None] = mapped_column(Text)


class EssentialNeed(TimestampMixin, Base):
    """A planned essential. A month is paid when a completed transaction links to it."""

    __tablename__ = "essential_needs"
    __table_args__ = (
        CheckConstraint("expected_amount_minor >= 0", name="amount_not_negative"),
        CheckConstraint("due_day BETWEEN 1 AND 31", name="due_day_valid"),
    )

    id: Mapped[IntPk]
    name: Mapped[str] = mapped_column(String(120), unique=True)
    category_id: Mapped[int | None] = mapped_column(ForeignKey("finance_categories.id"))
    priority: Mapped[Priority] = mapped_column(
        enum_type(Priority, "priority"), default=Priority.P2_REQUIRED
    )
    expected_amount_minor: Mapped[Minor]
    frequency: Mapped[Frequency] = mapped_column(
        enum_type(Frequency, "frequency"), default=Frequency.MONTHLY
    )
    due_day: Mapped[int | None]
    start_date: Mapped[date | None] = mapped_column(
        doc="First due from here. Also fixes which months a quarterly or yearly need falls in."
    )
    is_mandatory: Mapped[bool] = mapped_column(default=True)
    is_active: Mapped[bool] = mapped_column(default=True)
    notes: Mapped[str | None] = mapped_column(Text)


class FinanceTransaction(TimestampMixin, Base):
    """One movement of money. Direction comes from the type, so amounts are never negative."""

    __tablename__ = "finance_transactions"
    __table_args__ = (
        # A commitment that was not due this month is recorded as a skipped zero.
        CheckConstraint(
            "amount_minor > 0 OR (amount_minor = 0 AND status = 'skipped')",
            name="amount_positive_unless_skipped",
        ),
        CheckConstraint(_DESTINATION_RULE, name="destination_matches_type"),
        CheckConstraint(_NOT_TO_ITSELF, name="not_to_itself"),
        CheckConstraint(_TO_ENVELOPE_RULE, name="to_envelope_needs_account"),
        Index(None, "account_id", "transaction_date"),
        Index(None, "transaction_type", "transaction_date"),
    )

    id: Mapped[IntPk]
    transaction_date: Mapped[date] = mapped_column(index=True)
    transaction_type: Mapped[TransactionType] = mapped_column(
        enum_type(TransactionType, "transaction_type")
    )
    status: Mapped[TransactionStatus] = mapped_column(
        enum_type(TransactionStatus, "status"), default=TransactionStatus.COMPLETED
    )
    amount_minor: Mapped[Minor]
    title: Mapped[str] = mapped_column(String(120))
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"))
    envelope_id: Mapped[int | None] = mapped_column(ForeignKey("envelopes.id"), index=True)
    to_account_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id"), index=True)
    to_envelope_id: Mapped[int | None] = mapped_column(ForeignKey("envelopes.id"), index=True)
    category_id: Mapped[int | None] = mapped_column(ForeignKey("finance_categories.id"), index=True)
    necessity: Mapped[Necessity] = mapped_column(
        enum_type(Necessity, "necessity"), default=Necessity.UNCLASSIFIED
    )
    justification: Mapped[Justification] = mapped_column(
        enum_type(Justification, "justification"), default=Justification.NEEDS_REVIEW
    )
    merchant: Mapped[str | None] = mapped_column(String(120), index=True)
    payment_method: Mapped[PaymentMethod | None] = mapped_column(
        enum_type(PaymentMethod, "payment_method")
    )
    recurring_id: Mapped[int | None] = mapped_column(
        ForeignKey("recurring_transactions.id", ondelete="SET NULL"), index=True
    )
    essential_need_id: Mapped[int | None] = mapped_column(
        ForeignKey("essential_needs.id", ondelete="SET NULL"), index=True
    )
    receipt_path: Mapped[str | None] = mapped_column(String(500))
    notes: Mapped[str | None] = mapped_column(Text)

    account: Mapped[Account] = relationship(foreign_keys=[account_id])
    to_account: Mapped[Account | None] = relationship(foreign_keys=[to_account_id])
    envelope: Mapped[Envelope | None] = relationship(foreign_keys=[envelope_id])
    to_envelope: Mapped[Envelope | None] = relationship(foreign_keys=[to_envelope_id])
    category: Mapped[FinanceCategory | None] = relationship()
    tags: Mapped[list[TransactionTag]] = relationship(secondary=transaction_tag_map)
    goal_payments: Mapped[list[GoalContribution]] = relationship(
        cascade="all, delete-orphan",
        doc="At most one. Always has this transaction's date and amount.",
    )


class AllocationProfile(TimestampMixin, Base):
    """A named way to split income. At most one profile is active."""

    __tablename__ = "allocation_profiles"
    __table_args__ = (
        Index(
            "uq_allocation_profiles_one_active",
            "is_active",
            unique=True,
            sqlite_where=text("is_active = 1"),
        ),
    )

    id: Mapped[IntPk]
    name: Mapped[str] = mapped_column(String(80), unique=True)
    description: Mapped[str | None] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(default=False)
    is_system: Mapped[bool] = mapped_column(default=False)

    rules: Mapped[list[AllocationRule]] = relationship(
        back_populates="profile",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="AllocationRule.sort_order",
    )


class AllocationRule(Base):
    """One slice of a profile, in basis points (5000 = 50%)."""

    __tablename__ = "allocation_rules"
    __table_args__ = (
        UniqueConstraint("profile_id", "name"),
        CheckConstraint("percent_bp BETWEEN 0 AND 10000", name="percent_valid"),
    )

    id: Mapped[IntPk]
    profile_id: Mapped[int] = mapped_column(
        ForeignKey("allocation_profiles.id", ondelete="CASCADE")
    )
    name: Mapped[str] = mapped_column(String(80))
    bucket: Mapped[BudgetBucket | None] = mapped_column(enum_type(BudgetBucket, "bucket"))
    percent_bp: Mapped[int]
    category_ids: Mapped[list[int] | None] = mapped_column(
        JSON(none_as_null=True), doc="Spending in these categories counts against the slice."
    )
    sort_order: Mapped[int] = mapped_column(default=0)

    profile: Mapped[AllocationProfile] = relationship(back_populates="rules")


class MonthlyBudget(TimestampMixin, Base):
    """One slice of one month's budget.

    Rule names and percentages are copied here, not referenced, so later edits to a
    profile cannot change past months.
    """

    __tablename__ = "monthly_budgets"
    __table_args__ = (
        UniqueConstraint("year", "month", "name"),
        CheckConstraint("month BETWEEN 1 AND 12", name="month_valid"),
        CheckConstraint("percent_bp BETWEEN 0 AND 10000", name="percent_valid"),
        CheckConstraint("income_minor >= 0 AND allocated_minor >= 0", name="amounts_not_negative"),
    )

    id: Mapped[IntPk]
    year: Mapped[int]
    month: Mapped[int]
    name: Mapped[str] = mapped_column(String(80))
    bucket: Mapped[BudgetBucket | None] = mapped_column(enum_type(BudgetBucket, "bucket"))
    percent_bp: Mapped[int]
    income_minor: Mapped[Minor]
    allocated_minor: Mapped[Minor]
    category_ids: Mapped[list[int] | None] = mapped_column(JSON(none_as_null=True))
    source_profile_id: Mapped[int | None] = mapped_column(
        ForeignKey("allocation_profiles.id", ondelete="SET NULL")
    )
    closed_at: Mapped[datetime | None]


class FinancialGoal(TimestampMixin, Base):
    """A savings target, planned purchase or installment plan."""

    __tablename__ = "financial_goals"
    __table_args__ = (
        CheckConstraint("target_amount_minor > 0", name="target_positive"),
        CheckConstraint(
            "initial_amount_minor >= 0 AND "
            "(monthly_contribution_minor IS NULL OR monthly_contribution_minor >= 0)",
            name="amounts_not_negative",
        ),
        CheckConstraint("target_date IS NULL OR target_date >= start_date", name="dates_ordered"),
    )

    id: Mapped[IntPk]
    name: Mapped[str] = mapped_column(String(120))
    goal_type: Mapped[FinancialGoalType] = mapped_column(
        enum_type(FinancialGoalType, "goal_type"), default=FinancialGoalType.SAVINGS
    )
    target_amount_minor: Mapped[Minor]
    initial_amount_minor: Mapped[Minor] = mapped_column(default=0)
    monthly_contribution_minor: Mapped[Minor | None]
    start_date: Mapped[date]
    target_date: Mapped[date | None]
    account_id: Mapped[int | None] = mapped_column(ForeignKey("accounts.id"))
    status: Mapped[GoalStatus] = mapped_column(
        enum_type(GoalStatus, "status"), default=GoalStatus.ACTIVE
    )
    notes: Mapped[str | None] = mapped_column(Text)

    contributions: Mapped[list[GoalContribution]] = relationship(
        back_populates="goal", cascade="all, delete-orphan", passive_deletes=True
    )


class GoalContribution(TimestampMixin, Base):
    """Money put towards a goal, or taken back out when negative."""

    __tablename__ = "goal_contributions"
    __table_args__ = (CheckConstraint("amount_minor != 0", name="amount_not_zero"),)

    id: Mapped[IntPk]
    goal_id: Mapped[int] = mapped_column(
        ForeignKey("financial_goals.id", ondelete="CASCADE"), index=True
    )
    transaction_id: Mapped[int | None] = mapped_column(
        ForeignKey("finance_transactions.id", ondelete="SET NULL"), index=True
    )
    contribution_date: Mapped[date]
    amount_minor: Mapped[Minor]
    notes: Mapped[str | None] = mapped_column(Text)

    goal: Mapped[FinancialGoal] = relationship(back_populates="contributions")
