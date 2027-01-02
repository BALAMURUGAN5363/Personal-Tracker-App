"""Default data for a new database.

Seeding runs once per ``SEED_VERSION``, so defaults the user later renames or deletes are
not brought back. Within a run, rows that already exist are left exactly as they are.
"""

from __future__ import annotations

from collections.abc import Container
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.constants import (
    DEFAULT_STEPS_TARGET,
    AccountType,
    BudgetBucket,
    CategoryType,
    ChartType,
    MetricDataType,
    MetricKey,
    Necessity,
    PreferredDirection,
    SystemCategory,
)
from app.database.base import Base
from app.models import (
    Account,
    AllocationProfile,
    AllocationRule,
    AppSetting,
    Envelope,
    FinanceCategory,
    HealthMetric,
)

SEED_VERSION = 3
SEED_VERSION_KEY = "seed_version"
PRIMARY_ACCOUNT = "ICICI Bank"
DEFAULT_PROFILE = "50/30/20"

# name, type, counts towards "Total Balance in 3 Accounts"
ACCOUNTS = [
    (PRIMARY_ACCOUNT, AccountType.BANK, True),
    ("SBI Bank", AccountType.BANK, True),
    ("Canara Bank", AccountType.BANK, True),
    ("Credit Card", AccountType.CREDIT_CARD, False),
    ("Cash", AccountType.CASH, False),
]

ENVELOPES = [
    ("Family Expenses", BudgetBucket.NEEDS),
    ("Personal Expenses", BudgetBucket.WANTS),
    ("Savings", BudgetBucket.SAVINGS),
]

ALLOCATION_RULES = [
    ("Needs", BudgetBucket.NEEDS, 5_000),
    ("Wants", BudgetBucket.WANTS, 3_000),
    ("Savings", BudgetBucket.SAVINGS, 2_000),
]

_ESSENTIAL = Necessity.ESSENTIAL
_NON_ESSENTIAL = Necessity.NON_ESSENTIAL
_UNCLASSIFIED = Necessity.UNCLASSIFIED

CATEGORIES = [
    (CategoryType.INCOME, "Salary", _UNCLASSIFIED),
    (CategoryType.INCOME, "Bonus", _UNCLASSIFIED),
    (CategoryType.INCOME, "Interest", _UNCLASSIFIED),
    (CategoryType.INCOME, "Other Income", _UNCLASSIFIED),
    (CategoryType.REFUND, "Purchase Refund", _UNCLASSIFIED),
    (CategoryType.REFUND, "Reimbursement", _UNCLASSIFIED),
    (CategoryType.REFUND, "Allowance", _UNCLASSIFIED),
    (CategoryType.TRANSFER, "Account Transfer", _UNCLASSIFIED),
    (CategoryType.TRANSFER, "Envelope Transfer", _UNCLASSIFIED),
    (CategoryType.TRANSFER, "Allowance", _UNCLASSIFIED),
    (CategoryType.TRANSFER, "Cash Withdrawal", _UNCLASSIFIED),
    (CategoryType.TRANSFER, "Credit Card Bill", _UNCLASSIFIED),
    (CategoryType.EXPENSE, "Groceries", _ESSENTIAL),
    (CategoryType.EXPENSE, "Rent & Housing", _ESSENTIAL),
    (CategoryType.EXPENSE, "Utilities", _ESSENTIAL),
    (CategoryType.EXPENSE, "Mobile & Internet", _ESSENTIAL),
    (CategoryType.EXPENSE, "Fuel & Transport", _ESSENTIAL),
    (CategoryType.EXPENSE, "Medical", _ESSENTIAL),
    (CategoryType.EXPENSE, "Insurance", _ESSENTIAL),
    (CategoryType.EXPENSE, "Loan & EMI", _ESSENTIAL),
    (CategoryType.EXPENSE, "Family Support", _ESSENTIAL),
    (CategoryType.EXPENSE, "Education & Courses", _UNCLASSIFIED),
    (CategoryType.EXPENSE, "Gym & Fitness", _UNCLASSIFIED),
    (CategoryType.EXPENSE, "Household Items", _UNCLASSIFIED),
    (CategoryType.EXPENSE, "Dining Out", _NON_ESSENTIAL),
    (CategoryType.EXPENSE, "Shopping", _NON_ESSENTIAL),
    (CategoryType.EXPENSE, "Subscriptions", _NON_ESSENTIAL),
    (CategoryType.EXPENSE, "Entertainment", _NON_ESSENTIAL),
    (CategoryType.EXPENSE, "Travel", _NON_ESSENTIAL),
    (CategoryType.EXPENSE, "Gifts & Donations", _NON_ESSENTIAL),
    (CategoryType.EXPENSE, "Fees & Charges", _UNCLASSIFIED),
    (CategoryType.EXPENSE, "Hand Expense", _UNCLASSIFIED),
    (CategoryType.EXPENSE, "Other Expense", _UNCLASSIFIED),
]

# The migration that added keys gives the same ones to categories seeded before it.
SYSTEM_KEYS = {
    (CategoryType.INCOME, "Salary"): SystemCategory.SALARY,
    (CategoryType.INCOME, "Bonus"): SystemCategory.BONUS,
    (CategoryType.REFUND, "Purchase Refund"): SystemCategory.REFUND,
    (CategoryType.REFUND, "Reimbursement"): SystemCategory.REIMBURSEMENT,
    (CategoryType.REFUND, "Allowance"): SystemCategory.ALLOWANCE_RECEIVED,
    (CategoryType.TRANSFER, "Allowance"): SystemCategory.ALLOWANCE_TRANSFER,
    (CategoryType.TRANSFER, "Account Transfer"): SystemCategory.ACCOUNT_TRANSFER,
    (CategoryType.TRANSFER, "Envelope Transfer"): SystemCategory.ENVELOPE_TRANSFER,
    (CategoryType.TRANSFER, "Cash Withdrawal"): SystemCategory.CASH_WITHDRAWAL,
    (CategoryType.TRANSFER, "Credit Card Bill"): SystemCategory.CARD_BILL,
}

WORKOUT_TYPES = ["Strength Training", "Cycling", "Yoga", "Running", "Walking", "Gym", "Other"]

_HIGHER = PreferredDirection.HIGHER
_LOWER = PreferredDirection.LOWER
_RATING: dict[str, Any] = {
    "data_type": MetricDataType.RATING,
    "min_value": 1,
    "max_value": 5,
}

HEALTH_METRICS: list[dict[str, Any]] = [
    {
        "metric_key": "weight_kg",
        "display_name": "Weight (kg)",
        "category": "Body",
        "data_type": MetricDataType.DECIMAL,
        "unit": "kg",
        "min_value": 1,
        "max_value": 500,
    },
    {
        "metric_key": "sleep_hrs",
        "display_name": "Sleep (hrs)",
        "category": "Sleep",
        "data_type": MetricDataType.DECIMAL,
        "unit": "hrs",
        "min_value": 0,
        "max_value": 24,
        "preferred_direction": _HIGHER,
    },
    {
        "metric_key": "steps",
        "display_name": "Steps",
        "category": "Activity",
        "data_type": MetricDataType.INTEGER,
        "unit": "steps",
        "min_value": 0,
        "default_target": DEFAULT_STEPS_TARGET,
        "preferred_direction": _HIGHER,
        "chart_type": ChartType.BAR,
    },
    {
        "metric_key": "water_l",
        "display_name": "Water (L)",
        "category": "Nutrition",
        "data_type": MetricDataType.DECIMAL,
        "unit": "L",
        "min_value": 0,
        "preferred_direction": _HIGHER,
        "chart_type": ChartType.BAR,
    },
    {
        "metric_key": "workout_type",
        "display_name": "Workout Type",
        "category": "Activity",
        "data_type": MetricDataType.CATEGORY,
        "options": WORKOUT_TYPES,
        "chart_type": ChartType.PIE,
    },
    {
        "metric_key": "workout_min",
        "display_name": "Workout (min)",
        "category": "Activity",
        "data_type": MetricDataType.INTEGER,
        "unit": "min",
        "min_value": 0,
        "max_value": 1440,
        "preferred_direction": _HIGHER,
        "chart_type": ChartType.BAR,
    },
    {
        "metric_key": "calories_intake",
        "display_name": "Calories Intake",
        "category": "Nutrition",
        "data_type": MetricDataType.INTEGER,
        "unit": "kcal",
        "min_value": 0,
    },
    {
        "metric_key": "mood",
        "display_name": "Mood (1-5)",
        "category": "Wellbeing",
        "preferred_direction": _HIGHER,
        **_RATING,
    },
    {
        "metric_key": "sleep_quality",
        "display_name": "Sleep Quality",
        "category": "Sleep",
        "preferred_direction": _HIGHER,
        **_RATING,
    },
    {
        "metric_key": "energy_level",
        "display_name": "Energy Level",
        "category": "Wellbeing",
        "preferred_direction": _HIGHER,
        **_RATING,
    },
    {
        "metric_key": "stress_level",
        "display_name": "Stress Level",
        "category": "Wellbeing",
        "preferred_direction": _LOWER,
        **_RATING,
    },
    {
        "metric_key": "screen_time_hrs",
        "display_name": "Screen Time",
        "category": "Lifestyle",
        "data_type": MetricDataType.DECIMAL,
        "unit": "hrs",
        "min_value": 0,
        "max_value": 24,
        "preferred_direction": _LOWER,
    },
    {
        "metric_key": "meal_regularity",
        "display_name": "Meal Regularity",
        "category": "Nutrition",
        "preferred_direction": _HIGHER,
        **_RATING,
    },
]


class _Seeder:
    """Adds rows that are missing and counts them."""

    def __init__(self, session: Session) -> None:
        self.session = session
        self.created = 0

    def ensure[M: Base](self, model: type[M], key: dict[str, Any], **values: Any) -> tuple[M, bool]:
        existing = self.session.scalars(select(model).filter_by(**key)).one_or_none()
        if existing is not None:
            return existing, False
        row = model(**key, **values)
        self.session.add(row)
        self.session.flush()
        self.created += 1
        return row, True


def seed_defaults(session: Session) -> int:
    """Insert the default data if this version has not been seeded. Returns rows added."""
    marker = session.get(AppSetting, SEED_VERSION_KEY)
    if marker is not None and marker.value >= SEED_VERSION:
        return 0

    seeder = _Seeder(session)
    if marker is None:
        _seed_accounts(seeder)
        _seed_categories(seeder)
        _seed_allocation_profile(seeder)
        _seed_health_metrics(seeder)
    else:
        # Only what is new since that version, so nothing the user removed comes back.
        if marker.value < 2:
            _seed_categories(seeder, only={(CategoryType.REFUND, "Allowance")})
        _seed_health_metrics(seeder, only={MetricKey.MEAL_REGULARITY})

    if marker is None:
        session.add(AppSetting(key=SEED_VERSION_KEY, value=SEED_VERSION))
    else:
        marker.value = SEED_VERSION
    session.flush()
    return seeder.created


def _seed_accounts(seeder: _Seeder) -> None:
    for order, (name, account_type, in_total) in enumerate(ACCOUNTS):
        account, _ = seeder.ensure(
            Account,
            {"name": name},
            account_type=account_type,
            include_in_total=in_total,
            sort_order=order,
        )
        if name == PRIMARY_ACCOUNT:
            for position, (envelope, bucket) in enumerate(ENVELOPES):
                seeder.ensure(
                    Envelope,
                    {"account_id": account.id, "name": envelope},
                    bucket=bucket,
                    sort_order=position,
                )


def _seed_categories(
    seeder: _Seeder, only: Container[tuple[CategoryType, str]] | None = None
) -> None:
    for order, (category_type, name, necessity) in enumerate(CATEGORIES):
        if only is not None and (category_type, name) not in only:
            continue
        seeder.ensure(
            FinanceCategory,
            {"category_type": category_type, "name": name},
            default_necessity=necessity,
            system_key=SYSTEM_KEYS.get((category_type, name)),
            is_system=True,
            sort_order=order,
        )


def _seed_allocation_profile(seeder: _Seeder) -> None:
    has_active = seeder.session.scalar(select(AllocationProfile.id).filter_by(is_active=True))
    profile, is_new = seeder.ensure(
        AllocationProfile,
        {"name": DEFAULT_PROFILE},
        description="50% needs, 30% wants, 20% savings",
        is_active=has_active is None,
        is_system=True,
    )
    # Adding rules to an existing profile could push its total past 100%.
    if is_new:
        for order, (name, bucket, percent_bp) in enumerate(ALLOCATION_RULES):
            seeder.ensure(
                AllocationRule,
                {"profile_id": profile.id, "name": name},
                bucket=bucket,
                percent_bp=percent_bp,
                sort_order=order,
            )


def _seed_health_metrics(seeder: _Seeder, only: Container[str] | None = None) -> None:
    for order, metric in enumerate(HEALTH_METRICS):
        if only is not None and metric["metric_key"] not in only:
            continue
        values = {key: value for key, value in metric.items() if key != "metric_key"}
        seeder.ensure(
            HealthMetric,
            {"metric_key": metric["metric_key"]},
            is_system=True,
            sort_order=order,
            **values,
        )
