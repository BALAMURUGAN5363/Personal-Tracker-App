"""Wording for stored values."""

from __future__ import annotations

import re
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from enum import StrEnum

from app.core.constants import (
    NOT_AVAILABLE,
    AuditAction,
    BackupKind,
    BudgetBucket,
    BudgetStatus,
    ChartType,
    DueState,
    ExportFormat,
    ExportStatus,
    FinancialGoalType,
    Frequency,
    GoalMeasure,
    GoalPeriod,
    GoalStatus,
    HealthGoalState,
    HealthGoalType,
    ImportKind,
    InsightArea,
    InsightLevel,
    Justification,
    MetricDataType,
    Necessity,
    PaymentMethod,
    PreferredDirection,
    Priority,
    ReportKind,
    RowState,
    TransactionType,
    WasteRule,
)
from app.core.money_utils import format_inr, format_percent, group_indian
from app.schemas.comparison import Figure
from app.schemas.finance import TransactionRead
from app.schemas.health import MetricRead

NECESSITY = {
    Necessity.ESSENTIAL: "Essential",
    Necessity.NON_ESSENTIAL: "Non-essential",
    Necessity.UNCLASSIFIED: "Unclassified",
}
JUSTIFICATION = {
    Justification.JUSTIFIED: "Justified",
    Justification.UNWANTED: "Unwanted",
    Justification.NEEDS_REVIEW: "Needs review",
}
PAYMENT_METHOD = {
    PaymentMethod.UPI: "UPI",
    PaymentMethod.DEBIT_CARD: "Debit card",
    PaymentMethod.CREDIT_CARD: "Credit card",
    PaymentMethod.NET_BANKING: "Net banking",
    PaymentMethod.AUTO_DEBIT: "Auto debit",
    PaymentMethod.CASH: "Cash",
    PaymentMethod.OTHER: "Other",
}
TRANSACTION_TYPE = {
    TransactionType.INCOME: "Income",
    TransactionType.EXPENSE: "Expense",
    TransactionType.CREDIT_CARD_SPEND: "Card purchase",
    TransactionType.TRANSFER: "Transfer",
    TransactionType.CARD_SETTLEMENT: "Card bill payment",
    TransactionType.REFUND: "Refund or other credit",
}
PRIORITY = {
    Priority.P1_CRITICAL: "P1 Critical",
    Priority.P2_REQUIRED: "P2 Required",
    Priority.P3_ADJUSTABLE: "P3 Adjustable",
    Priority.P4_OPTIONAL: "P4 Optional",
}
FREQUENCY = {
    Frequency.MONTHLY: "Monthly",
    Frequency.QUARTERLY: "Every 3 months",
    Frequency.HALF_YEARLY: "Every 6 months",
    Frequency.YEARLY: "Yearly",
    Frequency.WEEKLY: "Weekly",
    Frequency.DAILY: "Daily",
    Frequency.ONCE: "Once",
}
DUE_STATE = {
    DueState.PAID: "Paid",
    DueState.PARTLY_PAID: "Partly paid",
    DueState.DUE: "Unpaid",
    DueState.OVERDUE: "Overdue",
    DueState.SKIPPED: "Skipped",
    DueState.NOT_DUE: "Not due",
}
BUDGET_STATUS = {
    BudgetStatus.COMFORTABLE: "Comfortable",
    BudgetStatus.APPROACHING: "Approaching",
    BudgetStatus.NEAR_LIMIT: "Near limit",
    BudgetStatus.OVERSPENT: "Overspent",
}
BUCKET = {
    BudgetBucket.NEEDS: "Family envelope",
    BudgetBucket.WANTS: "Personal envelope",
    BudgetBucket.SAVINGS: "Money saved",
}
WASTE_RULE = {
    WasteRule.UNUSED_RECURRING: "Unused repeat",
    WasteRule.REPEATED_SMALL: "Small spends",
    WasteRule.BUDGET_OVERSHOOT: "Over budget",
    WasteRule.IMPULSE_TAG: "Impulse",
    WasteRule.DUPLICATE: "Duplicate",
    WasteRule.SPENDING_SPIKE: "Spike",
    WasteRule.CONVENIENCE_FEE: "Fee",
}
GOAL_TYPE = {
    FinancialGoalType.SAVINGS: "Savings goal",
    FinancialGoalType.PURCHASE: "Planned purchase",
    FinancialGoalType.INSTALLMENT: "Installment plan",
}
GOAL_STATUS = {
    GoalStatus.ACTIVE: "Active",
    GoalStatus.PAUSED: "Paused",
    GoalStatus.COMPLETED: "Completed",
    GoalStatus.CANCELLED: "Cancelled",
}
DATA_TYPE = {
    MetricDataType.DECIMAL: "Number",
    MetricDataType.INTEGER: "Whole number",
    MetricDataType.RATING: "Rating",
    MetricDataType.CATEGORY: "List of choices",
    MetricDataType.BOOLEAN: "Yes or no",
    MetricDataType.TEXT: "Text",
}
DIRECTION = {
    PreferredDirection.NEUTRAL: "Neither",
    PreferredDirection.HIGHER: "Higher",
    PreferredDirection.LOWER: "Lower",
}
CHART_TYPE = {
    ChartType.LINE: "Line",
    ChartType.BAR: "Columns",
    ChartType.PIE: "Share of days",
    ChartType.NONE: "No chart",
}
GOAL_PERIOD = {
    GoalPeriod.DAILY: "Every day",
    GoalPeriod.WEEKLY: "Every week",
    GoalPeriod.MONTHLY: "Every month",
}
GOAL_MEASURE = {
    GoalMeasure.AVERAGE: "Average of the days logged",
    GoalMeasure.TOTAL: "Total of the days logged",
}
HEALTH_GOAL_TYPE = {
    HealthGoalType.MINIMUM: "At least",
    HealthGoalType.MAXIMUM: "At most",
    HealthGoalType.RANGE: "Between",
    HealthGoalType.BOOLEAN: "Done or logged",
}
HEALTH_GOAL_STATE = {
    HealthGoalState.MET: "Met",
    HealthGoalState.ON_TRACK: "On track",
    HealthGoalState.BEHIND: "Not there yet",
    HealthGoalState.MISSED: "Missed",
    HealthGoalState.NO_DATA: "Nothing logged",
}
HEALTH_GOAL_TONE = {
    HealthGoalState.MET: "good",
    HealthGoalState.ON_TRACK: "info",
    HealthGoalState.BEHIND: "warn",
    HealthGoalState.MISSED: "bad",
}
PERIOD_UNIT = {
    GoalPeriod.DAILY: "day",
    GoalPeriod.WEEKLY: "week",
    GoalPeriod.MONTHLY: "month",
}
INSIGHT_LEVEL = {
    InsightLevel.INFORMATION: "Information",
    InsightLevel.POSITIVE: "Positive progress",
    InsightLevel.NEEDS_REVIEW: "Needs review",
    InsightLevel.WARNING: "Warning",
}
INSIGHT_AREA = {InsightArea.FINANCE: "Finance", InsightArea.HEALTH: "Health"}
FIGURE = {
    Figure.INCOME: "Income",
    Figure.EXPENDITURE: "Expenditure",
    Figure.SAVINGS: "Savings",
    Figure.ESSENTIAL: "Essential",
    Figure.NON_ESSENTIAL: "Non-essential",
    Figure.UNWANTED: "Unwanted",
}
REPORT_KIND = {ReportKind.FINANCE: "Finance report", ReportKind.HEALTH: "Health report"}
EXPORT_FORMAT = {
    ExportFormat.XLSX: "Excel workbook",
    ExportFormat.PDF: "PDF",
    ExportFormat.CSV: "CSV",
}
EXPORT_STATUS = {ExportStatus.SUCCESS: "Saved", ExportStatus.FAILED: "Failed"}
IMPORT_KIND = {
    ImportKind.FINANCE_DATASHEET: "Monthly finance workbook",
    ImportKind.HEALTH_DATASHEET: "Health workbook",
    ImportKind.FINANCE_TABLE: "Other finance table",
    ImportKind.HEALTH_TABLE: "Other health table",
}
ROW_STATE = {
    RowState.NEW: "New",
    RowState.ERROR: "Problem",
    RowState.DUPLICATE: "Already saved",
    RowState.IGNORED: "Left out",
}
ROW_TONE = {RowState.NEW: "good", RowState.ERROR: "bad", RowState.DUPLICATE: "info"}
BACKUP_KIND = {
    BackupKind.AUTOMATIC: "Automatic",
    BackupKind.MANUAL: "Made by you",
    BackupKind.BEFORE_RESTORE: "Before a restore",
    BackupKind.BEFORE_IMPORT: "Before an import",
}
AUDIT_ACTION = {
    AuditAction.CREATE: "Added",
    AuditAction.UPDATE: "Changed",
    AuditAction.DELETE: "Deleted",
    AuditAction.RESTORE: "Restored",
}
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
# The style sheets colour these; the words always say the same thing.
DUE_TONE = {
    DueState.PAID: "good",
    DueState.PARTLY_PAID: "info",
    DueState.OVERDUE: "bad",
    DueState.DUE: "warn",
}
INSIGHT_TONE = {
    InsightLevel.INFORMATION: "info",
    InsightLevel.POSITIVE: "good",
    InsightLevel.NEEDS_REVIEW: "warn",
    InsightLevel.WARNING: "bad",
}
BUDGET_TONE = {
    BudgetStatus.COMFORTABLE: "good",
    BudgetStatus.APPROACHING: "info",
    BudgetStatus.NEAR_LIMIT: "warn",
    BudgetStatus.OVERSPENT: "bad",
}


def options[E: StrEnum](labels: dict[E, str]) -> list[tuple[str, E]]:
    return [(label, value) for value, label in labels.items()]


def format_date(day: date) -> str:
    return f"{day.day:02d} {day:%b %Y}"


def format_moment(moment: datetime) -> str:
    return f"{format_date(moment.date())}, {moment:%H:%M}"


def format_size(size_bytes: int | None) -> str:
    if size_bytes is None:
        return ""
    if size_bytes < 1_000_000:
        return f"{max(1, round(size_bytes / 1_000))} KB"
    return f"{size_bytes / 1_000_000:.1f} MB"


def humanize(name: str) -> str:
    """A stored name such as ``finance_transactions`` or ``amount_minor`` in words."""
    words = re.sub(r"_(minor|bp|id)$", "", name).replace("_", " ")
    return words[:1].upper() + words[1:]


def format_month(day: date) -> str:
    return f"{day:%B %Y}"


def signed_inr(amount_minor: int | None) -> str:
    return (
        f"{'+' if amount_minor is not None and amount_minor > 0 else ''}{format_inr(amount_minor)}"
    )


def signed_percent(value: Decimal | None) -> str:
    return f"{'+' if value is not None and value > 0 else ''}{format_percent(value)}"


def format_bp(percent_bp: int) -> str:
    """Basis points as a percentage: 5000 is ``50%`` and 1250 is ``12.5%``."""
    whole, part = divmod(percent_bp, 100)
    return f"{whole}.{part:02d}".rstrip("0").rstrip(".") + "%"


def place(row: TransactionRead) -> str:
    """Where the money was, such as ``ICICI Bank · Savings → SBI Bank``."""

    def part(account: str, envelope: str | None) -> str:
        return f"{account} · {envelope}" if envelope else account

    text = part(row.account_name, row.envelope_name)
    if row.to_account_name:
        text += f" → {part(row.to_account_name, row.to_envelope_name)}"
    return text


def classification(row: TransactionRead) -> str:
    if not row.is_spending:
        return ""
    return f"{NECESSITY[row.necessity]} · {JUSTIFICATION[row.justification]}"


def format_number(value: Decimal | float | None) -> str:
    """A health figure with up to two decimals, or none from 1,000 up. ``None`` is ``N/A``."""
    if value is None:
        return NOT_AVAILABLE
    number = Decimal(str(value))
    step = Decimal(1) if abs(number) >= 1_000 else Decimal("0.01")
    text = f"{abs(number).quantize(step, rounding=ROUND_HALF_UP):f}"
    whole, _, part = text.partition(".")
    part = part.rstrip("0")
    sign = "-" if number < 0 and (part or whole != "0") else ""
    return f"{sign}{group_indian(whole)}{'.' if part else ''}{part}"


def with_unit(value: Decimal | float | None, unit: str | None) -> str:
    text = format_number(value)
    return f"{text} {unit}" if unit and value is not None else text


def metric_value(metric: MetricRead, value: bool | int | float | str | None) -> str:
    """One day's value, or blank if it was not logged."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "Yes" if value else "No"
    return value if isinstance(value, str) else format_number(value)


def metric_average(metric: MetricRead, value: Decimal | None) -> str:
    """An average with its unit. For yes or no it is the share of days with a yes."""
    if metric.data_type is MetricDataType.BOOLEAN:
        return format_percent(None if value is None else (value * 100).quantize(Decimal(1)))
    return with_unit(value, metric.unit)


def metric_title(metric: MetricRead) -> str:
    """The name, with the unit if the name does not already say it."""
    words = re.findall(r"[^\s()]+", metric.display_name.lower())
    if metric.unit and metric.unit.lower() not in words:
        return f"{metric.display_name} ({metric.unit})"
    return metric.display_name


def count(number: int, noun: str) -> str:
    return f"{number} {noun}{'' if number == 1 else 's'}"


def goal_target(
    kind: HealthGoalType,
    low: Decimal | float | None,
    high: Decimal | float | None,
    unit: str | None,
) -> str:
    """A health goal's target in words, such as ``At least 8,000 steps``."""
    words = HEALTH_GOAL_TYPE[kind]
    if kind is HealthGoalType.MINIMUM:
        return f"{words} {with_unit(low, unit)}"
    if kind is HealthGoalType.MAXIMUM:
        return f"{words} {with_unit(high, unit)}"
    if kind is HealthGoalType.RANGE:
        return f"{words} {format_number(low)} and {with_unit(high, unit)}"
    return words
