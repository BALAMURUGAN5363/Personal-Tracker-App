"""All ORM models. Importing this package registers every table on ``Base.metadata``."""

from app.models.audit import AuditLog, ExportHistory
from app.models.finance import (
    Account,
    AllocationProfile,
    AllocationRule,
    Envelope,
    EssentialNeed,
    FinanceCategory,
    FinanceTransaction,
    FinancialGoal,
    GoalContribution,
    MonthlyBudget,
    RecurringTransaction,
    TransactionTag,
    transaction_tag_map,
)
from app.models.health import (
    HabitLog,
    HealthActivity,
    HealthEntry,
    HealthGoal,
    HealthGoalHistory,
    HealthHabit,
    HealthMetric,
    HealthMetricValue,
)
from app.models.settings import AppSetting, Reminder

__all__ = [
    "Account",
    "AllocationProfile",
    "AllocationRule",
    "AppSetting",
    "AuditLog",
    "Envelope",
    "EssentialNeed",
    "ExportHistory",
    "FinanceCategory",
    "FinanceTransaction",
    "FinancialGoal",
    "GoalContribution",
    "HabitLog",
    "HealthActivity",
    "HealthEntry",
    "HealthGoal",
    "HealthGoalHistory",
    "HealthHabit",
    "HealthMetric",
    "HealthMetricValue",
    "MonthlyBudget",
    "RecurringTransaction",
    "Reminder",
    "TransactionTag",
    "transaction_tag_map",
]
