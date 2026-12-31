"""DTOs for essentials, commitments, budgets, waste and goals. ``*_minor`` is paise."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Annotated, Self

from pydantic import Field, model_validator

from app.core.constants import (
    BudgetBucket,
    BudgetStatus,
    DueState,
    FinancialGoalType,
    Frequency,
    GoalStatus,
    Priority,
    TransactionType,
    WasteRule,
)
from app.core.validators import require_full_allocation
from app.schemas.common import EntryAmount, RequiredText, Schema
from app.schemas.finance import Notes, TransactionInput

DueDay = Annotated[int, Field(ge=1, le=31)]
PercentBp = Annotated[int, Field(strict=True, ge=0, le=10_000)]
PositiveAmount = Annotated[EntryAmount, Field(gt=0)]


# --- What the user enters -------------------------------------------------------------


class EssentialInput(Schema):
    """A planned essential. The amount is for each time it falls due."""

    name: RequiredText
    expected_amount_minor: PositiveAmount
    start_date: date = Field(description="Not due before this. Fixes quarterly and yearly months.")
    category_id: int | None = None
    priority: Priority = Priority.P2_REQUIRED
    frequency: Frequency = Frequency.MONTHLY
    due_day: DueDay | None = None
    is_mandatory: bool = True
    notes: Notes = None


class CommitmentInput(Schema):
    """A repeating payment: ``entry`` is what gets recorded each time it is paid.

    An amount of zero, for something that varies, needs the entry's status to be skipped.
    """

    entry: TransactionInput
    frequency: Frequency = Frequency.MONTHLY
    due_day: DueDay | None = None
    start_date: date
    end_date: date | None = None

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.end_date and self.end_date < self.start_date:
            raise ValueError("The end date must be on or after the start date")
        return self


class SliceInput(Schema):
    """One share of income.

    What counts against it is either an envelope or saving (``bucket``), or spending in
    some categories. With neither, the share is planned but not tracked.
    """

    name: RequiredText
    percent_bp: PercentBp
    bucket: BudgetBucket | None = None
    category_ids: tuple[int, ...] = ()

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.bucket and self.category_ids:
            raise ValueError(f"“{self.name}” can follow an envelope or categories, not both")
        return self


class ProfileInput(Schema):
    name: RequiredText
    slices: tuple[SliceInput, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def _check(self) -> Self:
        require_full_allocation(part.percent_bp for part in self.slices)
        names = [part.name.casefold() for part in self.slices]
        if len(set(names)) != len(names):
            raise ValueError("Each slice needs a different name")
        buckets = [part.bucket for part in self.slices if part.bucket]
        if len(set(buckets)) != len(buckets):
            raise ValueError("Two slices cannot follow the same envelope")
        categories = [c for part in self.slices for c in part.category_ids]
        if len(set(categories)) != len(categories):
            raise ValueError("A category can only belong to one slice")
        if categories and {BudgetBucket.NEEDS, BudgetBucket.WANTS} & set(buckets):
            # The same expense could be in an envelope and in a category.
            raise ValueError("Use envelopes or categories in one profile, not both")
        return self


class GoalInput(Schema):
    name: RequiredText
    goal_type: FinancialGoalType = FinancialGoalType.SAVINGS
    target_amount_minor: PositiveAmount
    initial_amount_minor: EntryAmount = 0
    monthly_contribution_minor: EntryAmount | None = None
    start_date: date
    target_date: date | None = None
    status: GoalStatus = GoalStatus.ACTIVE
    notes: Notes = None

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.target_date and self.target_date < self.start_date:
            raise ValueError("The target date must be on or after the start date")
        return self


# --- What the services return ---------------------------------------------------------


class DueStanding(Schema):
    """How one commitment stands in one month."""

    state: DueState
    times_due: int
    times_settled: int
    due_on: date | None = Field(description="The next unpaid due date.")
    expected_minor: int = Field(description="For the month, leaving out what was skipped.")
    paid_minor: int
    remaining_minor: int
    transaction_ids: tuple[int, ...]


class EssentialRead(Schema):
    id: int
    name: str
    category_id: int | None
    category_name: str | None
    priority: Priority
    expected_amount_minor: int
    frequency: Frequency
    due_day: int | None
    start_date: date
    is_mandatory: bool
    is_active: bool
    notes: str | None
    standing: DueStanding


class EssentialsMonth(Schema):
    month: date
    rows: list[EssentialRead]
    income_minor: int
    expected_minor: int
    mandatory_minor: int
    paid_minor: int
    remaining_minor: int
    coverage_ratio: Decimal | None = Field(description="Income / expected essential spending.")


class CommitmentRead(Schema):
    id: int
    details: CommitmentInput
    place: str
    is_active: bool
    standing: DueStanding

    @property
    def title(self) -> str:
        return self.details.entry.title

    @property
    def amount_minor(self) -> int:
        return self.details.entry.amount_minor

    @property
    def transaction_type(self) -> TransactionType:
        return self.details.entry.transaction_type


class CommitmentsMonth(Schema):
    month: date
    rows: list[CommitmentRead]
    expected_minor: int
    paid_minor: int
    remaining_minor: int


class Reminder(Schema):
    name: str
    amount_minor: int
    due_on: date
    is_overdue: bool


class SliceRead(Schema):
    name: str
    percent_bp: int
    bucket: BudgetBucket | None
    category_ids: tuple[int, ...]


class ProfileRead(Schema):
    id: int
    name: str
    is_active: bool
    is_system: bool
    slices: tuple[SliceRead, ...]


class BudgetLine(Schema):
    """One slice of one month. ``actual`` is ``None`` for a slice that is not tracked.

    For the savings slice ``actual`` is what was saved, which is good to exceed, so it has
    no status.
    """

    name: str
    percent_bp: int
    bucket: BudgetBucket | None
    category_ids: tuple[int, ...]
    allocated_minor: int
    actual_minor: int | None
    remaining_minor: int | None
    used_percent: Decimal | None
    status: BudgetStatus | None


class MonthBudget(Schema):
    month: date
    profile_name: str | None
    is_closed: bool = Field(description="A past month. Later profile edits cannot change it.")
    income_minor: int = Field(description="The income that was divided up.")
    recorded_income_minor: int = Field(description="Income in the ledger now.")
    lines: list[BudgetLine]
    untracked_minor: int = Field(description="Spending that no slice covers.")


class AnalysisRow(Schema):
    """Needs, wants and savings. ``savings`` is negative in a month with a deficit."""

    month: date | None
    income_minor: int
    needs_minor: int
    wants_minor: int
    savings_minor: int
    needs_percent: Decimal | None
    wants_percent: Decimal | None
    savings_percent: Decimal | None
    outside_minor: int = Field(description="Spent from neither the needs nor wants envelope.")


class BudgetAnalysis(Schema):
    year: int
    months: list[AnalysisRow]
    total: AnalysisRow
    target_bp: dict[BudgetBucket, int]


class WasteFlag(Schema):
    rule: WasteRule
    amount_minor: int
    reason: str


class WasteItem(Schema):
    """One expense that is waste or may be. ``flags`` is empty when the user marked it."""

    transaction_id: int
    transaction_date: date
    title: str
    merchant: str | None
    category_name: str | None
    amount_minor: int
    wasted_minor: int = Field(description="The avoidable part, never more than the amount.")
    is_confirmed: bool
    flags: tuple[WasteFlag, ...]


class AvoidableExpense(Schema):
    name: str
    amount_minor: int
    count: int
    is_confirmed: bool


class WasteReport(Schema):
    items: list[WasteItem]
    expenditure_minor: int
    income_minor: int
    confirmed_minor: int
    suspected_minor: int
    confirmed_of_expenses: Decimal | None
    confirmed_of_income: Decimal | None
    suspected_of_expenses: Decimal | None
    suspected_of_income: Decimal | None
    avoidable_monthly_minor: int
    projected_annual_minor: int
    top: list[AvoidableExpense]


class ContributionRead(Schema):
    id: int
    contribution_date: date
    amount_minor: int
    transaction_id: int | None
    notes: str | None


class GoalRead(Schema):
    id: int
    name: str
    goal_type: FinancialGoalType
    target_amount_minor: int
    initial_amount_minor: int
    monthly_contribution_minor: int | None
    start_date: date
    target_date: date | None
    status: GoalStatus
    notes: str | None
    saved_minor: int
    remaining_minor: int
    progress_percent: Decimal | None
    is_complete: bool
    is_late: bool = Field(description="The target date has passed with money still to find.")
    required_monthly_minor: int | None = Field(
        description="To finish by the target date. None without one."
    )
    payments_left: int | None = Field(description="At the planned monthly amount.")
    finishes_in: date | None = Field(description="The month the planned amount gets there.")
    is_on_track: bool | None
    contributions: list[ContributionRead]
