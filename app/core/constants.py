"""Shared constants and enumerations.

Enum values are stored in the database, so changing one requires a migration.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Final

APP_NAME: Final = "PersonalPulse"
# The installer looks for this to see whether the app is open (installer/personal_pulse.iss).
APP_MUTEX: Final = "PersonalPulseIsRunning"
DATABASE_FILENAME: Final = "personal_tracker.db"
CURRENCY_CODE: Final = "INR"
CURRENCY_SYMBOL: Final = "₹"
NOT_AVAILABLE: Final = "N/A"

MINOR_PER_MAJOR: Final = 100
# SQLite stores integers in 64 signed bits.
MAX_AMOUNT_MINOR: Final = 2**63 - 1
# One entry is capped far lower so that totals over many entries still fit.
MAX_ENTRY_MINOR: Final = 10**14

# Percentages are stored as whole basis points: 50% == 5_000.
FULL_ALLOCATION_BP: Final = 10_000

DEFAULT_STEPS_TARGET: Final = 8_000


class AccountType(StrEnum):
    BANK = "bank"
    CREDIT_CARD = "credit_card"
    CASH = "cash"


class BudgetBucket(StrEnum):
    """The three sides of the 50/30/20 rule."""

    NEEDS = "needs"
    WANTS = "wants"
    SAVINGS = "savings"


class CategoryType(StrEnum):
    INCOME = "income"
    EXPENSE = "expense"
    TRANSFER = "transfer"
    REFUND = "refund"


class SystemCategory(StrEnum):
    """Categories the app relies on, found by key so that renaming them is safe."""

    SALARY = "salary"
    BONUS = "bonus"
    REFUND = "refund"
    REIMBURSEMENT = "reimbursement"
    ALLOWANCE_RECEIVED = "allowance_received"
    ALLOWANCE_TRANSFER = "allowance_transfer"
    ACCOUNT_TRANSFER = "account_transfer"
    ENVELOPE_TRANSFER = "envelope_transfer"
    CASH_WITHDRAWAL = "cash_withdrawal"
    CARD_BILL = "card_bill"


class TransactionType(StrEnum):
    INCOME = "income"
    EXPENSE = "expense"
    TRANSFER = "transfer"
    REFUND = "refund"
    CREDIT_CARD_SPEND = "credit_card_spend"
    CARD_SETTLEMENT = "card_settlement"


CATEGORY_TYPE_FOR: Final = {
    TransactionType.INCOME: CategoryType.INCOME,
    TransactionType.REFUND: CategoryType.REFUND,
    TransactionType.EXPENSE: CategoryType.EXPENSE,
    TransactionType.CREDIT_CARD_SPEND: CategoryType.EXPENSE,
    TransactionType.TRANSFER: CategoryType.TRANSFER,
    TransactionType.CARD_SETTLEMENT: CategoryType.TRANSFER,
}
INFLOW_TYPES: Final = frozenset({TransactionType.INCOME, TransactionType.REFUND})
SPENDING_TYPES: Final = frozenset({TransactionType.EXPENSE, TransactionType.CREDIT_CARD_SPEND})
# Money moving between the user's own accounts: neither income nor spending.
MOVEMENT_TYPES: Final = frozenset({TransactionType.TRANSFER, TransactionType.CARD_SETTLEMENT})


class TransactionStatus(StrEnum):
    COMPLETED = "completed"
    PENDING = "pending"
    SKIPPED = "skipped"


class Necessity(StrEnum):
    ESSENTIAL = "essential"
    NON_ESSENTIAL = "non_essential"
    UNCLASSIFIED = "unclassified"


class Justification(StrEnum):
    JUSTIFIED = "justified"
    UNWANTED = "unwanted"
    NEEDS_REVIEW = "needs_review"


class PaymentMethod(StrEnum):
    UPI = "upi"
    DEBIT_CARD = "debit_card"
    CREDIT_CARD = "credit_card"
    NET_BANKING = "net_banking"
    AUTO_DEBIT = "auto_debit"
    CASH = "cash"
    OTHER = "other"


class Priority(StrEnum):
    P1_CRITICAL = "p1_critical"
    P2_REQUIRED = "p2_required"
    P3_ADJUSTABLE = "p3_adjustable"
    P4_OPTIONAL = "p4_optional"


class Frequency(StrEnum):
    ONCE = "once"
    DAILY = "daily"
    WEEKLY = "weekly"
    MONTHLY = "monthly"
    QUARTERLY = "quarterly"
    HALF_YEARLY = "half_yearly"
    YEARLY = "yearly"


class DueState(StrEnum):
    """How a commitment stands in one month. Worked out, never stored."""

    PAID = "paid"
    PARTLY_PAID = "partly_paid"
    DUE = "due"
    OVERDUE = "overdue"
    SKIPPED = "skipped"
    NOT_DUE = "not_due"


class BudgetStatus(StrEnum):
    """How much of a budget is used: under 70%, 70-90%, 90-100%, over 100%."""

    COMFORTABLE = "comfortable"
    APPROACHING = "approaching"
    NEAR_LIMIT = "near_limit"
    OVERSPENT = "overspent"


class WasteRule(StrEnum):
    UNUSED_RECURRING = "unused_recurring"
    REPEATED_SMALL = "repeated_small"
    BUDGET_OVERSHOOT = "budget_overshoot"
    IMPULSE_TAG = "impulse_tag"
    DUPLICATE = "duplicate"
    SPENDING_SPIKE = "spending_spike"
    CONVENIENCE_FEE = "convenience_fee"


class FinancialGoalType(StrEnum):
    SAVINGS = "savings"
    PURCHASE = "purchase"
    INSTALLMENT = "installment"


class GoalStatus(StrEnum):
    ACTIVE = "active"
    PAUSED = "paused"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


class MetricDataType(StrEnum):
    DECIMAL = "decimal"
    INTEGER = "integer"
    RATING = "rating"
    CATEGORY = "category"
    BOOLEAN = "boolean"
    TEXT = "text"


class PreferredDirection(StrEnum):
    HIGHER = "higher"
    LOWER = "lower"
    NEUTRAL = "neutral"


class ChartType(StrEnum):
    LINE = "line"
    BAR = "bar"
    PIE = "pie"
    NONE = "none"


class HealthGoalType(StrEnum):
    MINIMUM = "minimum"
    MAXIMUM = "maximum"
    RANGE = "range"
    BOOLEAN = "boolean"


class GoalPeriod(StrEnum):
    DAILY = "daily"
    WEEKLY = "weekly"
    MONTHLY = "monthly"


class GoalMeasure(StrEnum):
    """How a week's or month's values become the one figure a goal is checked against."""

    AVERAGE = "average"
    TOTAL = "total"


class HealthGoalState(StrEnum):
    """How a goal stands in one period. Worked out, never stored."""

    MET = "met"
    ON_TRACK = "on_track"
    BEHIND = "behind"
    MISSED = "missed"
    NO_DATA = "no_data"


class MetricKey(StrEnum):
    """Built-in health metrics the app relies on, found by key so that renaming them is safe."""

    WEIGHT = "weight_kg"
    SLEEP = "sleep_hrs"
    STEPS = "steps"
    WATER = "water_l"
    WORKOUT_TYPE = "workout_type"
    WORKOUT_MIN = "workout_min"
    CALORIES = "calories_intake"
    MOOD = "mood"
    SLEEP_QUALITY = "sleep_quality"
    ENERGY = "energy_level"
    STRESS = "stress_level"
    SCREEN_TIME = "screen_time_hrs"
    MEAL_REGULARITY = "meal_regularity"


NUMERIC_TYPES: Final = frozenset(
    {MetricDataType.DECIMAL, MetricDataType.INTEGER, MetricDataType.RATING}
)


class InsightLevel(StrEnum):
    """How much attention an insight asks for. Worked out, never stored."""

    INFORMATION = "information"
    POSITIVE = "positive"
    NEEDS_REVIEW = "needs_review"
    WARNING = "warning"


class InsightArea(StrEnum):
    FINANCE = "finance"
    HEALTH = "health"


class AuditAction(StrEnum):
    CREATE = "create"
    UPDATE = "update"
    DELETE = "delete"
    RESTORE = "restore"


class ExportFormat(StrEnum):
    PDF = "pdf"
    XLSX = "xlsx"
    CSV = "csv"
    ZIP = "zip"


class ExportStatus(StrEnum):
    SUCCESS = "success"
    FAILED = "failed"


class ReportKind(StrEnum):
    FINANCE = "finance"
    HEALTH = "health"


class ImportKind(StrEnum):
    """What a file holds and how it is laid out."""

    FINANCE_DATASHEET = "finance_datasheet"
    HEALTH_DATASHEET = "health_datasheet"
    FINANCE_TABLE = "finance_table"
    HEALTH_TABLE = "health_table"


class RowState(StrEnum):
    """What importing would do with one row of a file."""

    NEW = "new"
    DUPLICATE = "duplicate"
    ERROR = "error"
    IGNORED = "ignored"


class BackupKind(StrEnum):
    """Why a backup was made. Stored in its file name."""

    AUTOMATIC = "automatic"
    MANUAL = "manual"
    BEFORE_RESTORE = "before_restore"
    BEFORE_IMPORT = "before_import"
