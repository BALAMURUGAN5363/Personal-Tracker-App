"""DTOs for reports, exports and their history. Every ``*_minor`` field is integer paise."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from pydantic import Field

from app.core.constants import BudgetBucket, ExportFormat, ExportStatus, ReportKind
from app.core.date_utils import DateRange
from app.schemas.common import Schema
from app.schemas.comparison import PeriodComparison
from app.schemas.finance import DashboardData, TransactionRead
from app.schemas.health import (
    HabitConsistency,
    HealthEntryRead,
    HealthGoalRead,
    HealthSummary,
    MetricRead,
    TrendPoint,
)
from app.schemas.planning import AnalysisRow, MonthBudget


class ReportOptions(Schema):
    kind: ReportKind
    period: DateRange
    include_notes: bool = True
    hide_sensitive: bool = Field(
        default=False,
        description="Leaves out payees, accounts and balances, or weight, calories and mood.",
    )


class Check(Schema):
    """A total as the dashboard shows it beside the same total added up from the report's rows."""

    name: str
    dashboard: Decimal | int | None
    rows: Decimal | int | None
    is_money: bool = True

    @property
    def agrees(self) -> bool:
        return self.dashboard == self.rows


class MonthFigures(Schema):
    month: date
    income_minor: int
    expenditure_minor: int
    savings_minor: int
    expenditure_change: Decimal | None = Field(description="Against the month before.")


class FinanceReport(Schema):
    options: ReportOptions
    created_at: datetime
    data: DashboardData
    income: list[TransactionRead]
    credits: list[TransactionRead] = Field(description="Refunds and others that are not income.")
    expenses: list[TransactionRead]
    transfers: list[TransactionRead]
    not_counted: int = Field(description="Pending and skipped entries, left out of every total.")
    budgets: list[MonthBudget]
    analysis: list[AnalysisRow] = Field(description="Whole months, then their total.")
    target_bp: dict[BudgetBucket, int]
    months: list[MonthFigures] = Field(description="Whole months that the period touches.")
    comparison: PeriodComparison
    checks: list[Check]


class HealthMonth(Schema):
    month: date
    summary: HealthSummary


class HealthReport(Schema):
    options: ReportOptions
    created_at: datetime
    summary: HealthSummary
    metrics: list[MetricRead]
    entries: list[HealthEntryRead] = Field(description="Oldest first.")
    trends: dict[str, list[TrendPoint]]
    habits: list[HabitConsistency]
    goals: list[HealthGoalRead]
    months: list[HealthMonth] = Field(description="Whole months that the period touches.")
    checks: list[Check]


class ExportResult(Schema):
    path: Path
    size_bytes: int


class ExportRecord(Schema):
    id: int
    created_at: datetime = Field(description="In UTC.")
    report_type: str
    export_format: ExportFormat
    period_start: date | None
    period_end: date | None
    file_path: str
    file_size_bytes: int | None
    status: ExportStatus
    error_message: str | None
