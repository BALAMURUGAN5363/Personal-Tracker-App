"""DTOs for comparing periods and for spending patterns. ``*_minor`` is paise."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from enum import StrEnum

from pydantic import Field

from app.schemas.common import Schema


class Figure(StrEnum):
    """What is compared between two periods, in the order it is shown."""

    INCOME = "income"
    EXPENDITURE = "expenditure"
    SAVINGS = "savings"
    ESSENTIAL = "essential"
    NON_ESSENTIAL = "non_essential"
    UNWANTED = "unwanted"


class Change(Schema):
    """One amount in two periods."""

    name: str = Field(description="A Figure, or the name of a category.")
    current_minor: int
    previous_minor: int | None = Field(description="None for an average of no months.")
    change_minor: int | None
    change_percent: Decimal | None = Field(
        description="None when the earlier amount is missing, zero, or negative as in a deficit."
    )
    is_better: bool | None = Field(description="None when unchanged or neither is better.")


class PeriodComparison(Schema):
    """``previous`` covers all averaged months when ``averaged_months`` is set."""

    current_start: date
    current_end: date
    previous_start: date
    previous_end: date
    averaged_months: int | None = Field(
        description="Months in the average, which may be 0. None when nothing is averaged."
    )
    days_elapsed: int = Field(description="Days of the current period so far.")
    days_total: int
    figures: list[Change]
    categories: list[Change] = Field(description="The largest change first.")

    @property
    def is_under_way(self) -> bool:
        return self.days_elapsed < self.days_total

    def figure(self, figure: Figure) -> Change:
        return next(change for change in self.figures if change.name == figure)


class YearRow(Schema):
    month: date | None = Field(description="None for the total.")
    expenditure_minor: int
    savings_minor: int
    income_minor: int


class YearSummary(Schema):
    year: int
    months: list[YearRow]
    total: YearRow


class DaySpending(Schema):
    day: date
    amount_minor: int
    is_future: bool


class WeekdaySpending(Schema):
    weekday: int = Field(description="0 is Monday.")
    days: int = Field(description="How many there have been so far, also without spending.")
    total_minor: int
    average_minor: int | None


class SpendingPattern(Schema):
    days: list[DaySpending]
    weekdays: list[WeekdaySpending]
    highest_minor: int


class MonthToDate(Schema):
    """Spending up to and including a day, and where that pace would end."""

    month: date
    days_elapsed: int
    days_in_month: int
    spent_minor: int
    daily_average_minor: int | None
    projected_minor: int | None = Field(description="An estimate. None before the month starts.")
    previous_spent_minor: int = Field(description="Over the same days of the month before.")
    previous_days: int
    change_percent: Decimal | None
