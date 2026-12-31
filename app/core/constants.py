"""Shared constants and enumerations.

Enum values are stored in the database, so changing one requires a migration.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Final

APP_NAME: Final = "PersonalPulse"
DATABASE_FILENAME: Final = "personal_tracker.db"
CURRENCY_CODE: Final = "INR"
CURRENCY_SYMBOL: Final = "₹"
NOT_AVAILABLE: Final = "N/A"

MINOR_PER_MAJOR: Final = 100
# SQLite stores integers in 64 signed bits.
MAX_AMOUNT_MINOR: Final = 2**63 - 1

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


class TransactionType(StrEnum):
    INCOME = "income"
    EXPENSE = "expense"
    TRANSFER = "transfer"
    REFUND = "refund"
    CREDIT_CARD_SPEND = "credit_card_spend"
    CARD_SETTLEMENT = "card_settlement"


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
