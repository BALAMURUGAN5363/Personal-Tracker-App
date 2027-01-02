"""DTOs for the overview and its insights. ``*_minor`` is paise."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from pydantic import Field

from app.core.constants import InsightArea, InsightLevel
from app.schemas.common import Schema
from app.schemas.comparison import MonthToDate
from app.schemas.finance import CashflowSummary
from app.schemas.health import (
    CorrelationRead,
    HabitConsistency,
    HabitRead,
    HealthEntryRead,
    HealthGoalRead,
    MetricRead,
    Streak,
)
from app.schemas.planning import BudgetLine, GoalRead, Reminder


class Insight(Schema):
    level: InsightLevel
    area: InsightArea
    title: str
    detail: str


class FinanceFacts(Schema):
    """What the finance rules look at, all for the month that ``pace`` is about."""

    summary: CashflowSummary
    pace: MonthToDate
    budget: list[BudgetLine]
    suspected_waste_minor: int
    payments: list[Reminder]
    goals: list[GoalRead]
    days_since_entry: int | None = Field(description="None when nothing was ever recorded.")


class MetricWeek(Schema):
    """One metric's average over the last seven days."""

    metric: MetricRead
    average: Decimal | None
    days: int


class HealthFacts(Schema):
    weeks: list[MetricWeek] = Field(description="Metrics with a target to reach.")
    habits: list[HabitConsistency] = Field(description="Over the last 30 days.")
    goals: list[HealthGoalRead]
    logging_streak: Streak
    missing_days: tuple[date, ...]
    days_since_entry: int | None = Field(description="None when nothing was ever logged.")


class HabitProgress(Schema):
    """Active habits, each counted as done once it reached its target for now."""

    habits: list[HabitRead]
    done: int
    total: int
    percent: Decimal | None


class Overview(Schema):
    day: date
    month_start: date
    month_end: date
    summary: CashflowSummary
    pace: MonthToDate
    entry: HealthEntryRead | None
    habits: HabitProgress
    payments: list[Reminder] = Field(description="Unpaid, due by the end of the month or sooner.")
    payments_minor: int
    goals: list[GoalRead] = Field(description="Unfinished, the nearest date first.")
    health_goals: list[HealthGoalRead]
    missing_days: tuple[date, ...] = Field(description="Without a health entry, newest first.")
    days_since_finance_entry: int | None
    insights: list[Insight] = Field(description="The most pressing first.")
    links: list[CorrelationRead] = Field(description="Exploratory. Never a cause.")
