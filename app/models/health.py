"""Health tables. Daily values are stored one row per metric, so metrics can be added freely."""

from __future__ import annotations

from datetime import date, time

from sqlalchemy import JSON, CheckConstraint, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.constants import (
    ChartType,
    GoalMeasure,
    GoalPeriod,
    HealthGoalType,
    MetricDataType,
    PreferredDirection,
)
from app.database.base import Base, IntPk, TimestampMixin, enum_type


class HealthMetric(TimestampMixin, Base):
    """The definition of something tracked daily, built in or user defined."""

    __tablename__ = "health_metrics"
    __table_args__ = (
        CheckConstraint(
            "min_value IS NULL OR max_value IS NULL OR min_value <= max_value",
            name="limits_ordered",
        ),
    )

    id: Mapped[IntPk]
    metric_key: Mapped[str] = mapped_column(String(50), unique=True)
    display_name: Mapped[str] = mapped_column(String(80))
    category: Mapped[str] = mapped_column(String(50))
    data_type: Mapped[MetricDataType] = mapped_column(enum_type(MetricDataType, "data_type"))
    unit: Mapped[str | None] = mapped_column(String(20))
    preferred_direction: Mapped[PreferredDirection] = mapped_column(
        enum_type(PreferredDirection, "preferred_direction"), default=PreferredDirection.NEUTRAL
    )
    default_target: Mapped[float | None]
    min_value: Mapped[float | None]
    max_value: Mapped[float | None]
    options: Mapped[list[str] | None] = mapped_column(
        JSON(none_as_null=True), doc="Choices for category metrics."
    )
    chart_type: Mapped[ChartType] = mapped_column(
        enum_type(ChartType, "chart_type"), default=ChartType.LINE
    )
    is_system: Mapped[bool] = mapped_column(default=False)
    is_active: Mapped[bool] = mapped_column(default=True)
    sort_order: Mapped[int] = mapped_column(default=0)


class HealthEntry(TimestampMixin, Base):
    """A daily log. Extra sessions on the same day use the next ``session_no``."""

    __tablename__ = "health_entries"
    __table_args__ = (
        UniqueConstraint("entry_date", "session_no"),
        CheckConstraint("session_no >= 1", name="session_valid"),
    )

    id: Mapped[IntPk]
    entry_date: Mapped[date]
    session_no: Mapped[int] = mapped_column(default=1)
    sleep_start: Mapped[time | None]
    wake_time: Mapped[time | None]
    notes: Mapped[str | None] = mapped_column(Text)

    values: Mapped[list[HealthMetricValue]] = relationship(
        back_populates="entry", cascade="all, delete-orphan", passive_deletes=True
    )
    activities: Mapped[list[HealthActivity]] = relationship(
        back_populates="entry", cascade="all, delete-orphan", passive_deletes=True
    )


class HealthMetricValue(Base):
    """One metric's value in one entry. A metric that was not logged has no row."""

    __tablename__ = "health_metric_values"
    __table_args__ = (
        UniqueConstraint("entry_id", "metric_id"),
        CheckConstraint("(value_number IS NULL) != (value_text IS NULL)", name="one_value"),
    )

    id: Mapped[IntPk]
    entry_id: Mapped[int] = mapped_column(ForeignKey("health_entries.id", ondelete="CASCADE"))
    metric_id: Mapped[int] = mapped_column(ForeignKey("health_metrics.id"), index=True)
    value_number: Mapped[float | None]
    value_text: Mapped[str | None] = mapped_column(Text)
    is_manual_override: Mapped[bool] = mapped_column(
        default=False, doc="Sleep typed by hand instead of computed from the two times."
    )

    entry: Mapped[HealthEntry] = relationship(back_populates="values")
    metric: Mapped[HealthMetric] = relationship()


class HealthActivity(TimestampMixin, Base):
    """A single workout, for days with more than one."""

    __tablename__ = "health_activities"
    __table_args__ = (
        CheckConstraint("duration_min >= 0", name="duration_not_negative"),
        CheckConstraint("distance_km >= 0", name="distance_not_negative"),
        CheckConstraint("calories_burned >= 0", name="calories_not_negative"),
    )

    id: Mapped[IntPk]
    entry_id: Mapped[int] = mapped_column(
        ForeignKey("health_entries.id", ondelete="CASCADE"), index=True
    )
    activity_type: Mapped[str] = mapped_column(String(50))
    duration_min: Mapped[int]
    distance_km: Mapped[float | None]
    calories_burned: Mapped[int | None]
    notes: Mapped[str | None] = mapped_column(Text)

    entry: Mapped[HealthEntry] = relationship(back_populates="activities")


class HealthHabit(TimestampMixin, Base):
    __tablename__ = "health_habits"
    __table_args__ = (CheckConstraint("target_count >= 1", name="target_positive"),)

    id: Mapped[IntPk]
    name: Mapped[str] = mapped_column(String(80), unique=True)
    description: Mapped[str | None] = mapped_column(Text)
    period: Mapped[GoalPeriod] = mapped_column(
        enum_type(GoalPeriod, "period"), default=GoalPeriod.DAILY
    )
    target_count: Mapped[int] = mapped_column(default=1, doc="Completions wanted per period.")
    start_date: Mapped[date]
    is_active: Mapped[bool] = mapped_column(default=True)
    sort_order: Mapped[int] = mapped_column(default=0)

    logs: Mapped[list[HabitLog]] = relationship(
        back_populates="habit", cascade="all, delete-orphan", passive_deletes=True
    )


class HabitLog(TimestampMixin, Base):
    __tablename__ = "habit_logs"
    __table_args__ = (UniqueConstraint("habit_id", "log_date"),)

    id: Mapped[IntPk]
    habit_id: Mapped[int] = mapped_column(ForeignKey("health_habits.id", ondelete="CASCADE"))
    log_date: Mapped[date] = mapped_column(index=True)
    is_completed: Mapped[bool] = mapped_column(default=True)
    notes: Mapped[str | None] = mapped_column(Text)

    habit: Mapped[HealthHabit] = relationship(back_populates="logs")


class HealthGoal(TimestampMixin, Base):
    """A target for one metric over a day, week or month."""

    __tablename__ = "health_goals"
    __table_args__ = (
        CheckConstraint(
            "(goal_type = 'minimum' AND target_min IS NOT NULL AND target_max IS NULL) OR "
            "(goal_type = 'maximum' AND target_max IS NOT NULL AND target_min IS NULL) OR "
            "(goal_type = 'range' AND target_min IS NOT NULL AND target_max IS NOT NULL "
            "AND target_min <= target_max) OR "
            "(goal_type = 'boolean' AND target_min IS NULL AND target_max IS NULL)",
            name="targets_match_type",
        ),
        CheckConstraint("end_date IS NULL OR end_date >= start_date", name="dates_ordered"),
    )

    id: Mapped[IntPk]
    metric_id: Mapped[int] = mapped_column(ForeignKey("health_metrics.id"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    goal_type: Mapped[HealthGoalType] = mapped_column(enum_type(HealthGoalType, "goal_type"))
    period: Mapped[GoalPeriod] = mapped_column(
        enum_type(GoalPeriod, "period"), default=GoalPeriod.DAILY
    )
    measure: Mapped[GoalMeasure] = mapped_column(
        enum_type(GoalMeasure, "measure"), default=GoalMeasure.AVERAGE, server_default="average"
    )
    target_min: Mapped[float | None]
    target_max: Mapped[float | None]
    start_date: Mapped[date]
    end_date: Mapped[date | None]
    is_active: Mapped[bool] = mapped_column(default=True)

    metric: Mapped[HealthMetric] = relationship()
    history: Mapped[list[HealthGoalHistory]] = relationship(
        back_populates="goal", cascade="all, delete-orphan", passive_deletes=True
    )


class HealthGoalHistory(TimestampMixin, Base):
    """The outcome of a goal for one finished period, with the targets that applied then."""

    __tablename__ = "health_goal_history"
    __table_args__ = (
        UniqueConstraint("goal_id", "period_start"),
        CheckConstraint("period_end >= period_start", name="dates_ordered"),
    )

    id: Mapped[IntPk]
    goal_id: Mapped[int] = mapped_column(ForeignKey("health_goals.id", ondelete="CASCADE"))
    period_start: Mapped[date]
    period_end: Mapped[date]
    target_min: Mapped[float | None]
    target_max: Mapped[float | None]
    actual_value: Mapped[float | None]
    is_achieved: Mapped[bool]

    goal: Mapped[HealthGoal] = relationship(back_populates="history")
