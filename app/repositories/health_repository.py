"""Queries for health metrics, entries, habits and goals. Callers own the session."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import date

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session, joinedload, selectinload

from app.core.date_utils import DateRange
from app.models import (
    HabitLog,
    HealthActivity,
    HealthEntry,
    HealthGoal,
    HealthHabit,
    HealthMetric,
    HealthMetricValue,
)

# The app keeps one entry per day. The schema leaves room for more sessions.
MAIN_SESSION = 1


class HealthRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    # --- Metrics ----------------------------------------------------------------------

    def metrics(self, *, active_only: bool = False) -> Sequence[HealthMetric]:
        query = select(HealthMetric).order_by(HealthMetric.sort_order, HealthMetric.id)
        if active_only:
            query = query.where(HealthMetric.is_active)
        return self.session.scalars(query).all()

    def metric(self, metric_id: int) -> HealthMetric | None:
        return self.session.get(HealthMetric, metric_id)

    def metric_by_key(self, key: str) -> HealthMetric | None:
        return self.session.scalars(select(HealthMetric).filter_by(metric_key=key)).one_or_none()

    def metric_named(self, name: str) -> HealthMetric | None:
        return self.session.scalars(
            select(HealthMetric)
            .where(func.lower(HealthMetric.display_name) == name.lower())
            .limit(1)
        ).one_or_none()

    def next_metric_position(self) -> int:
        highest = self.session.scalar(select(func.max(HealthMetric.sort_order)))
        return 0 if highest is None else highest + 1

    def value_counts(self) -> dict[int, int]:
        query = select(HealthMetricValue.metric_id, func.count()).group_by(
            HealthMetricValue.metric_id
        )
        return {row[0]: row[1] for row in self.session.execute(query)}

    def metric_values(self, metric_id: int) -> Sequence[HealthMetricValue]:
        return self.session.scalars(
            select(HealthMetricValue).filter_by(metric_id=metric_id).order_by(HealthMetricValue.id)
        ).all()

    def goals_for(self, metric_id: int) -> Sequence[HealthGoal]:
        return self.session.scalars(select(HealthGoal).filter_by(metric_id=metric_id)).all()

    def delete_metric_values(self, metric_id: int) -> None:
        """Also removes the entries that held nothing else."""
        entries = list(
            self.session.scalars(
                select(HealthMetricValue.entry_id).where(HealthMetricValue.metric_id == metric_id)
            )
        )
        self.session.execute(
            delete(HealthMetricValue).where(HealthMetricValue.metric_id == metric_id)
        )
        self.session.execute(
            delete(HealthEntry).where(
                HealthEntry.id.in_(entries),
                HealthEntry.notes.is_(None),
                HealthEntry.sleep_start.is_(None),
                HealthEntry.wake_time.is_(None),
                ~select(HealthMetricValue.id).filter_by(entry_id=HealthEntry.id).exists(),
                ~select(HealthActivity.id).filter_by(entry_id=HealthEntry.id).exists(),
            )
        )
        self.session.expire_all()

    # --- Entries ----------------------------------------------------------------------

    def entry(self, entry_id: int) -> HealthEntry | None:
        return self.session.get(HealthEntry, entry_id)

    def entry_on(self, day: date) -> HealthEntry | None:
        return self.session.scalars(
            select(HealthEntry).filter_by(entry_date=day, session_no=MAIN_SESSION)
        ).one_or_none()

    def entries(self, period: DateRange) -> Sequence[HealthEntry]:
        """Newest first, with their values."""
        return self.session.scalars(
            select(HealthEntry)
            .where(
                HealthEntry.session_no == MAIN_SESSION,
                HealthEntry.entry_date.between(period.start, period.end),
            )
            .options(selectinload(HealthEntry.values).joinedload(HealthMetricValue.metric))
            .order_by(HealthEntry.entry_date.desc())
        ).all()

    def entry_dates(self, period: DateRange | None = None) -> list[date]:
        query = (
            select(HealthEntry.entry_date)
            .where(HealthEntry.session_no == MAIN_SESSION)
            .order_by(HealthEntry.entry_date)
        )
        if period is not None:
            query = query.where(HealthEntry.entry_date.between(period.start, period.end))
        return list(self.session.scalars(query))

    def first_entry_date(self) -> date | None:
        return self.session.scalar(
            select(func.min(HealthEntry.entry_date)).where(HealthEntry.session_no == MAIN_SESSION)
        )

    def daily_values(
        self, keys: Iterable[str], period: DateRange | None = None
    ) -> dict[str, dict[date, float | str]]:
        """What was logged for each metric, by day. Days without a value are left out."""
        wanted = list(keys)
        query = (
            select(
                HealthMetric.metric_key,
                HealthEntry.entry_date,
                HealthMetricValue.value_number,
                HealthMetricValue.value_text,
            )
            .join(HealthMetricValue.metric)
            .join(HealthMetricValue.entry)
            .where(HealthMetric.metric_key.in_(wanted), HealthEntry.session_no == MAIN_SESSION)
            .order_by(HealthEntry.entry_date)
        )
        if period is not None:
            query = query.where(HealthEntry.entry_date.between(period.start, period.end))
        found: dict[str, dict[date, float | str]] = {key: {} for key in wanted}
        for key, day, number, text in self.session.execute(query):
            found[key][day] = text if number is None else number
        return found

    # --- Habits -----------------------------------------------------------------------

    def habits(self) -> Sequence[HealthHabit]:
        return self.session.scalars(
            select(HealthHabit)
            .options(selectinload(HealthHabit.logs))
            .order_by(HealthHabit.is_active.desc(), HealthHabit.sort_order, HealthHabit.id)
        ).all()

    def habit(self, habit_id: int) -> HealthHabit | None:
        return self.session.get(HealthHabit, habit_id)

    def habit_named(self, name: str) -> HealthHabit | None:
        return self.session.scalars(
            select(HealthHabit).where(func.lower(HealthHabit.name) == name.lower()).limit(1)
        ).one_or_none()

    def next_habit_position(self) -> int:
        highest = self.session.scalar(select(func.max(HealthHabit.sort_order)))
        return 0 if highest is None else highest + 1

    def habit_log(self, habit_id: int, day: date) -> HabitLog | None:
        return self.session.scalars(
            select(HabitLog).filter_by(habit_id=habit_id, log_date=day)
        ).one_or_none()

    # --- Goals ------------------------------------------------------------------------

    def goals(self) -> Sequence[HealthGoal]:
        return self.session.scalars(
            select(HealthGoal)
            .options(joinedload(HealthGoal.metric), selectinload(HealthGoal.history))
            .order_by(HealthGoal.is_active.desc(), HealthGoal.id)
        ).all()

    def goal(self, goal_id: int) -> HealthGoal | None:
        return self.session.get(HealthGoal, goal_id)
