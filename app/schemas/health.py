"""DTOs for health metrics, daily entries, analytics, habits and goals."""

from __future__ import annotations

from datetime import date, time
from decimal import Decimal
from typing import Annotated, Any, Self

from pydantic import (
    AllowInfNan,
    BeforeValidator,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from app.core.constants import (
    NUMERIC_TYPES,
    ChartType,
    GoalMeasure,
    GoalPeriod,
    HealthGoalState,
    HealthGoalType,
    MetricDataType,
    PreferredDirection,
)
from app.schemas.common import RequiredText, Schema, blank_to_none
from app.schemas.finance import Notes

type MetricValue = bool | int | float | Decimal | str

Finite = Annotated[float, AllowInfNan(False)]
ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50)]
Unit = Annotated[
    Annotated[str, StringConstraints(strip_whitespace=True, max_length=20)] | None,
    BeforeValidator(blank_to_none),
]
Key = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{0,49}$")]

RATING_LIMITS = (1, 5)
MAX_RATING_STEPS = 10

CHARTS_FOR = {
    MetricDataType.DECIMAL: (ChartType.LINE, ChartType.BAR, ChartType.NONE),
    MetricDataType.INTEGER: (ChartType.LINE, ChartType.BAR, ChartType.NONE),
    MetricDataType.RATING: (ChartType.LINE, ChartType.BAR, ChartType.NONE),
    MetricDataType.CATEGORY: (ChartType.PIE, ChartType.NONE),
    MetricDataType.BOOLEAN: (ChartType.PIE, ChartType.NONE),
    MetricDataType.TEXT: (ChartType.NONE,),
}


# --- What the user enters -------------------------------------------------------------


class MetricInput(Schema):
    """Something to track daily. Only numbers and ratings have limits and a target."""

    display_name: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)
    ]
    metric_key: Key | None = Field(default=None, description="Made from the name if left out.")
    category: ShortText = "Custom"
    data_type: MetricDataType = MetricDataType.DECIMAL
    unit: Unit = None
    preferred_direction: PreferredDirection = PreferredDirection.NEUTRAL
    default_target: Finite | None = None
    min_value: Finite | None = None
    max_value: Finite | None = None
    options: tuple[ShortText, ...] = ()
    chart_type: ChartType | None = Field(default=None, description="The usual one if left out.")

    @model_validator(mode="before")
    @classmethod
    def _fill_in(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        data = dict(data)
        kind = data.get("data_type", MetricDataType.DECIMAL)
        if kind == MetricDataType.RATING:
            for name, limit in zip(("min_value", "max_value"), RATING_LIMITS, strict=True):
                if data.get(name) is None:
                    data[name] = limit
        if data.get("chart_type") is None and kind in CHARTS_FOR:
            data["chart_type"] = CHARTS_FOR[MetricDataType(kind)][0]
        return data

    @model_validator(mode="after")
    def _check(self) -> Self:
        numbers = (self.min_value, self.max_value, self.default_target)
        if self.data_type not in NUMERIC_TYPES and any(n is not None for n in numbers):
            raise ValueError("Only numbers and ratings can have limits or a target")
        if self.data_type in (MetricDataType.INTEGER, MetricDataType.RATING) and any(
            n is not None and not float(n).is_integer() for n in numbers
        ):
            raise ValueError("Limits and the target must be whole numbers for this type")
        low, high, target = numbers
        if low is not None and high is not None and low > high:
            raise ValueError("The lowest value must not be above the highest")
        if target is not None and (
            (low is not None and target < low) or (high is not None and target > high)
        ):
            raise ValueError("The target must be within the limits")
        if self.data_type is MetricDataType.RATING:
            assert low is not None and high is not None
            if not 1 <= high - low <= MAX_RATING_STEPS:
                raise ValueError(f"A rating needs between 2 and {MAX_RATING_STEPS + 1} steps")
        if self.data_type is MetricDataType.CATEGORY:
            if len({option.lower() for option in self.options}) != len(self.options):
                raise ValueError("Each choice must be different")
            if not self.options:
                raise ValueError("Enter at least one choice")
        elif self.options:
            raise ValueError("Only a list of choices can have choices")
        if self.chart_type not in CHARTS_FOR[self.data_type]:
            raise ValueError("That chart does not suit this type")
        return self


class HealthEntryInput(Schema):
    """One day. Anything not logged is simply left out of ``values``.

    Sleep is worked out from the two times unless ``values`` has hours of its own.
    """

    entry_date: date
    sleep_start: time | None = None
    wake_time: time | None = None
    values: dict[str, MetricValue | None] = Field(default_factory=dict)
    notes: Notes = None

    @field_validator("values", mode="before")
    @classmethod
    def _as_entered(cls, values: Any) -> Any:
        """Blank text is the same as nothing."""
        if isinstance(values, dict):
            return {key: blank_to_none(value) for key, value in values.items()}
        return values


HABIT_LIMITS = {GoalPeriod.DAILY: 1, GoalPeriod.WEEKLY: 7, GoalPeriod.MONTHLY: 28}


class HabitInput(Schema):
    """Done or not done on a day. ``target_count`` is how many days per period."""

    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
    start_date: date
    description: Notes = None
    period: GoalPeriod = GoalPeriod.DAILY
    target_count: Annotated[int, Field(ge=1)] = 1

    @model_validator(mode="after")
    def _check(self) -> Self:
        limit = HABIT_LIMITS[self.period]
        if self.target_count > limit:
            raise ValueError(f"A {self.period.value} habit can be done at most {limit} times")
        return self


class HealthGoalInput(Schema):
    """A target for one metric.

    A boolean goal is met by a "yes", or for other metrics by logging anything at all, at
    least once in the period. ``measure`` only matters for weeks and months.
    """

    metric_id: int
    name: RequiredText
    goal_type: HealthGoalType
    start_date: date
    period: GoalPeriod = GoalPeriod.DAILY
    measure: GoalMeasure = GoalMeasure.AVERAGE
    target_min: Finite | None = None
    target_max: Finite | None = None
    end_date: date | None = None

    @model_validator(mode="after")
    def _check(self) -> Self:
        wants_min = self.goal_type in (HealthGoalType.MINIMUM, HealthGoalType.RANGE)
        wants_max = self.goal_type in (HealthGoalType.MAXIMUM, HealthGoalType.RANGE)
        for wanted, value, word in (
            (wants_min, self.target_min, "lowest"),
            (wants_max, self.target_max, "highest"),
        ):
            if wanted and value is None:
                raise ValueError(f"Enter the {word} value to aim for")
            if not wanted and value is not None:
                raise ValueError(f"This kind of goal has no {word} value")
        if (
            self.target_min is not None
            and self.target_max is not None
            and self.target_min > self.target_max
        ):
            raise ValueError("The lowest value must not be above the highest")
        if self.end_date is not None and self.end_date < self.start_date:
            raise ValueError("The goal cannot end before it starts")
        return self


# --- What the services return ---------------------------------------------------------


class MetricRead(Schema):
    id: int
    metric_key: str
    display_name: str
    category: str
    data_type: MetricDataType
    unit: str | None
    preferred_direction: PreferredDirection
    default_target: float | None
    min_value: float | None
    max_value: float | None
    options: tuple[str, ...]
    chart_type: ChartType
    is_system: bool
    is_active: bool
    days_logged: int = 0

    @property
    def is_numeric(self) -> bool:
        return self.data_type in NUMERIC_TYPES


class HealthEntryRead(Schema):
    """One day. ``values`` holds only what was logged, including for hidden metrics."""

    id: int
    entry_date: date
    sleep_start: time | None
    wake_time: time | None
    sleep_is_manual: bool = Field(description="Hours typed by hand, not from the two times.")
    values: dict[str, bool | int | float | str]
    notes: str | None


class RollingAverage(Schema):
    """Averages over the days logged in the last 7 and 30 calendar days."""

    last_7: Decimal | None
    last_30: Decimal | None


class HealthSummary(Schema):
    """The figures of the health datasheet. Averages are ``None`` when nothing was logged."""

    average_weight_kg: Decimal | None
    average_sleep_hrs: Decimal | None
    total_steps: int
    average_daily_steps: Decimal | None
    days_at_steps_target: int
    steps_target: int
    average_water_l: Decimal | None
    total_workout_min: int
    average_calories_intake: Decimal | None
    average_mood: Decimal | None
    rolling: dict[str, RollingAverage] = Field(description="By metric key, up to the last day.")
    days_logged: int
    missing_days: tuple[date, ...] = Field(
        description="Past days without an entry, since the first entry ever made."
    )


class TrendPoint(Schema):
    day: date
    value: Decimal | None
    average_7: Decimal | None
    average_30: Decimal | None


class MetricStats(Schema):
    """One metric over one period. Yes/no metrics count a yes as 1."""

    start: date
    end: date
    days_logged: int
    average: Decimal | None
    total: Decimal | None
    lowest: Decimal | None
    highest: Decimal | None
    counts: dict[str, int] = Field(description="Days for each choice or answer.")


class MetricComparison(Schema):
    current: MetricStats
    other: MetricStats
    change: Decimal | None = Field(description="In the average.")
    change_percent: Decimal | None
    is_better: bool | None = Field(description="None if neither direction is preferred.")


class Streak(Schema):
    """Counted in days, weeks or months. Today or this week may still be open."""

    current: int
    longest: int


class CorrelationRead(Schema):
    """An exploratory link between two metrics. It never shows that one causes the other."""

    title: str
    pairing: str = Field(description="Which days were put side by side.")
    days: int
    coefficient: Decimal | None = Field(description="Pearson r, or None if it says nothing.")
    strength: str


class HabitRead(Schema):
    id: int
    name: str
    description: str | None
    period: GoalPeriod
    target_count: int
    start_date: date
    is_active: bool
    is_done: bool = Field(description="On the day asked about.")
    done_in_period: int = Field(description="In that day's day, week or month.")
    streak: Streak


class HabitConsistency(Schema):
    """How many of the finished days, weeks or months in a period reached the target."""

    habit_id: int
    name: str
    period: GoalPeriod
    achieved: int
    counted: int
    percent: Decimal | None


class GoalPeriodRead(Schema):
    period_start: date
    period_end: date
    target_min: float | None
    target_max: float | None
    actual: Decimal | None
    days_logged: int
    state: HealthGoalState


class HealthGoalRead(Schema):
    id: int
    metric: MetricRead
    name: str
    goal_type: HealthGoalType
    period: GoalPeriod
    measure: GoalMeasure
    target_min: float | None
    target_max: float | None
    start_date: date
    end_date: date | None
    is_active: bool
    current: GoalPeriodRead | None = Field(description="None before it starts or once it ended.")
    finished: list[GoalPeriodRead] = Field(description="Newest first.")
    met_count: int
    counted: int = Field(description="Finished periods with something logged.")
    success_percent: Decimal | None
    streak: Streak
