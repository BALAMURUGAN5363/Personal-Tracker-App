"""Habits ticked off by the day, their streaks and how consistent they are."""

from __future__ import annotations

from collections import Counter
from datetime import date

from sqlalchemy.orm import Session, sessionmaker

from app.core.constants import AuditAction
from app.core.date_utils import DateRange
from app.core.exceptions import ConfirmationRequiredError, NotFoundError, ValidationError
from app.database.session import session_scope
from app.models import HabitLog, HealthHabit
from app.repositories.health_repository import HealthRepository
from app.schemas.health import HabitConsistency, HabitInput, HabitRead
from app.services.audit import column_values, record_audit
from app.services.health.periods import period_number, periods_in, streak_of
from app.services.health.values import share_of

_TABLE = HealthHabit.__tablename__


class HabitService:
    def __init__(self, factory: sessionmaker[Session]) -> None:
        self._factory = factory

    def habits(
        self, *, on: date | None = None, today: date | None = None, active_only: bool = False
    ) -> list[HabitRead]:
        """Every habit, active ones first, with whether it was done ``on`` a day."""
        today = today or date.today()
        with self._factory() as session:
            return [
                _to_read(habit, on or today, today)
                for habit in HealthRepository(session).habits()
                if habit.is_active or not active_only
            ]

    def create(self, data: HabitInput) -> int:
        with session_scope(self._factory) as session:
            repository = HealthRepository(session)
            _require_free_name(repository, data.name)
            habit = HealthHabit(**data.model_dump(), sort_order=repository.next_habit_position())
            session.add(habit)
            session.flush()
            record_audit(session, AuditAction.CREATE, _TABLE, habit.id, None, column_values(habit))
            return habit.id

    def update(self, habit_id: int, data: HabitInput) -> None:
        with session_scope(self._factory) as session:
            repository = HealthRepository(session)
            habit = _require(repository, habit_id)
            _require_free_name(repository, data.name, habit)
            if any(log.log_date < data.start_date for log in habit.logs):
                raise ValidationError(
                    "This habit was already done before that day", field="start_date"
                )
            old = column_values(habit)
            for name, value in data.model_dump().items():
                setattr(habit, name, value)
            session.flush()
            record_audit(session, AuditAction.UPDATE, _TABLE, habit_id, old, column_values(habit))

    def set_active(self, habit_id: int, active: bool) -> None:
        with session_scope(self._factory) as session:
            habit = _require(HealthRepository(session), habit_id)
            old = column_values(habit)
            habit.is_active = active
            record_audit(session, AuditAction.UPDATE, _TABLE, habit_id, old, column_values(habit))

    def delete(self, habit_id: int, *, confirmed: bool = False) -> None:
        with session_scope(self._factory) as session:
            habit = _require(HealthRepository(session), habit_id)
            if not confirmed:
                raise ConfirmationRequiredError(f"Delete “{habit.name}” and its history?")
            record_audit(session, AuditAction.DELETE, _TABLE, habit_id, column_values(habit), None)
            session.delete(habit)

    def set_done(
        self, habit_id: int, day: date, done: bool = True, *, today: date | None = None
    ) -> None:
        """Tick a habit for a day, or take the tick away. Doing either twice is harmless."""
        if day > (today or date.today()):
            raise ValidationError("A habit cannot be done on a day still to come")
        with session_scope(self._factory) as session:
            repository = HealthRepository(session)
            habit = _require(repository, habit_id)
            if day < habit.start_date:
                start = habit.start_date
                raise ValidationError(f"This habit starts on {start.day} {start:%B %Y}")
            log = repository.habit_log(habit_id, day)
            if done and log is None:
                log = HabitLog(habit_id=habit_id, log_date=day, is_completed=True)
                session.add(log)
                session.flush()
                record_audit(
                    session,
                    AuditAction.CREATE,
                    HabitLog.__tablename__,
                    log.id,
                    None,
                    column_values(log),
                )
            elif not done and log is not None:
                record_audit(
                    session,
                    AuditAction.DELETE,
                    HabitLog.__tablename__,
                    log.id,
                    column_values(log),
                    None,
                )
                session.delete(log)

    def consistency(
        self, period: DateRange, *, today: date | None = None
    ) -> list[HabitConsistency]:
        """For active habits, the days, weeks or months ending in ``period`` that were kept.

        One that is still under way, or that the habit started partway through, only counts
        once its target is reached.
        """
        today = today or date.today()
        with self._factory() as session:
            return [
                _consistency(habit, period, today)
                for habit in HealthRepository(session).habits()
                if habit.is_active
            ]


def _require(repository: HealthRepository, habit_id: int) -> HealthHabit:
    habit = repository.habit(habit_id)
    if habit is None:
        raise NotFoundError("That habit no longer exists")
    return habit


def _require_free_name(
    repository: HealthRepository, name: str, habit: HealthHabit | None = None
) -> None:
    other = repository.habit_named(name)
    if other is not None and other is not habit:
        raise ValidationError(f"There is already a habit called “{other.name}”", field="name")


def _done_dates(habit: HealthHabit) -> set[date]:
    return {log.log_date for log in habit.logs if log.is_completed}


def _achieved(habit: HealthHabit) -> set[int]:
    """The numbers of the days, weeks or months in which the target was reached."""
    counts = Counter(period_number(day, habit.period) for day in _done_dates(habit))
    return {number for number, count in counts.items() if count >= habit.target_count}


def _to_read(habit: HealthHabit, on: date, today: date) -> HabitRead:
    done = _done_dates(habit)
    number = period_number(on, habit.period)
    return HabitRead(
        id=habit.id,
        name=habit.name,
        description=habit.description,
        period=habit.period,
        target_count=habit.target_count,
        start_date=habit.start_date,
        is_active=habit.is_active,
        is_done=on in done,
        done_in_period=sum(period_number(day, habit.period) == number for day in done),
        streak=streak_of(_achieved(habit), period_number(today, habit.period)),
    )


def _consistency(habit: HealthHabit, span: DateRange, today: date) -> HabitConsistency:
    achieved = _achieved(habit)
    kept = counted = 0
    for step in periods_in(span, habit.period):
        if step.end > span.end or step.end < habit.start_date or step.start > today:
            continue
        is_kept = period_number(step.start, habit.period) in achieved
        is_whole = step.start >= habit.start_date and step.end < today
        if is_kept or is_whole:
            counted += 1
            kept += is_kept
    return HabitConsistency(
        habit_id=habit.id,
        name=habit.name,
        period=habit.period,
        achieved=kept,
        counted=counted,
        percent=share_of(kept, counted),
    )
