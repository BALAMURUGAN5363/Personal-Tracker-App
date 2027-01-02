"""Daily, weekly and monthly targets for health metrics."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy.orm import Session, sessionmaker

from app.core.constants import (
    AuditAction,
    GoalMeasure,
    GoalPeriod,
    HealthGoalState,
    HealthGoalType,
    MetricDataType,
    PreferredDirection,
)
from app.core.date_utils import DateRange
from app.core.exceptions import ConfirmationRequiredError, NotFoundError, ValidationError
from app.core.validators import require_in_range
from app.database.session import session_scope
from app.models import HealthGoal, HealthGoalHistory, HealthMetric
from app.repositories.health_repository import HealthRepository
from app.schemas.health import GoalPeriodRead, HealthGoalInput, HealthGoalRead
from app.services.audit import column_values, record_audit
from app.services.health.periods import period_number, periods_in, streak_of
from app.services.health.values import average_of, metric_read, share_of, total_of

_TABLE = HealthGoal.__tablename__
_GOOD = (HealthGoalState.MET, HealthGoalState.ON_TRACK)

type _Logged = dict[date, float | str]
type _Targets = tuple[float | None, float | None]


class HealthGoalService:
    def __init__(self, factory: sessionmaker[Session]) -> None:
        self._factory = factory

    def goals(self, *, today: date | None = None) -> list[HealthGoalRead]:
        """Every goal, active ones first."""
        today = today or date.today()
        with self._factory() as session:
            repository = HealthRepository(session)
            goals = repository.goals()
            logged = repository.daily_values({goal.metric.metric_key for goal in goals})
            return [_to_read(goal, logged[goal.metric.metric_key], today) for goal in goals]

    def goal(self, goal_id: int, *, today: date | None = None) -> HealthGoalRead:
        with self._factory() as session:
            repository = HealthRepository(session)
            goal = _require(repository, goal_id)
            return _to_read(goal, _logged(repository, goal), today or date.today())

    def create(self, data: HealthGoalInput) -> int:
        with session_scope(self._factory) as session:
            metric = HealthRepository(session).metric(data.metric_id)
            if metric is None:
                raise NotFoundError("That metric no longer exists")
            _require_suitable(metric, data)
            goal = HealthGoal(**data.model_dump())
            session.add(goal)
            session.flush()
            record_audit(session, AuditAction.CREATE, _TABLE, goal.id, None, column_values(goal))
            return goal.id

    def update(self, goal_id: int, data: HealthGoalInput, *, today: date | None = None) -> None:
        """Change a goal. Finished periods keep the targets that applied to them."""
        with session_scope(self._factory) as session:
            repository = HealthRepository(session)
            goal = _require(repository, goal_id)
            if (data.metric_id, data.period, data.measure) != (
                goal.metric_id,
                goal.period,
                goal.measure,
            ):
                raise ValidationError(
                    "What a goal measures is fixed. Add a new goal for something else"
                )
            _require_suitable(goal.metric, data)
            if (data.target_min, data.target_max) != (goal.target_min, goal.target_max):
                _keep_targets(goal, _logged(repository, goal), today or date.today())
            old = column_values(goal)
            for name, value in data.model_dump().items():
                setattr(goal, name, value)
            session.flush()
            record_audit(session, AuditAction.UPDATE, _TABLE, goal_id, old, column_values(goal))

    def set_active(self, goal_id: int, active: bool) -> None:
        with session_scope(self._factory) as session:
            goal = _require(HealthRepository(session), goal_id)
            old = column_values(goal)
            goal.is_active = active
            record_audit(session, AuditAction.UPDATE, _TABLE, goal_id, old, column_values(goal))

    def delete(self, goal_id: int, *, confirmed: bool = False) -> None:
        with session_scope(self._factory) as session:
            goal = _require(HealthRepository(session), goal_id)
            if not confirmed:
                raise ConfirmationRequiredError(
                    f"Delete the goal “{goal.name}”? What you logged is kept."
                )
            record_audit(session, AuditAction.DELETE, _TABLE, goal_id, column_values(goal), None)
            session.delete(goal)


def _require(repository: HealthRepository, goal_id: int) -> HealthGoal:
    goal = repository.goal(goal_id)
    if goal is None:
        raise NotFoundError("That goal no longer exists")
    return goal


def _require_suitable(metric: HealthMetric, data: HealthGoalInput) -> None:
    if data.goal_type is HealthGoalType.BOOLEAN:
        return
    if metric.data_type not in (
        MetricDataType.DECIMAL,
        MetricDataType.INTEGER,
        MetricDataType.RATING,
    ):
        raise ValidationError(
            f"{metric.display_name} is not a number, so the goal can only be to log it"
        )
    if data.period is not GoalPeriod.DAILY and data.measure is GoalMeasure.TOTAL:
        if metric.data_type is MetricDataType.RATING:
            raise ValidationError("Ratings can be averaged but not added up")
        return
    for target in (data.target_min, data.target_max):
        if target is not None:
            require_in_range(
                target,
                field=f"The target for {metric.display_name}",
                minimum=metric.min_value,
                maximum=metric.max_value,
            )


def _logged(repository: HealthRepository, goal: HealthGoal) -> _Logged:
    return repository.daily_values([goal.metric.metric_key])[goal.metric.metric_key]


def _keep_targets(goal: HealthGoal, logged: _Logged, today: date) -> None:
    """Store the targets of the periods that are over, before they change.

    The outcome is stored as it stands but worked out again whenever it is shown, so an
    entry filled in late still counts.
    """
    stored = {row.period_start for row in goal.history}
    for step in _steps(goal, today):
        if step.end < today and step.start not in stored:
            result = _evaluate(goal, step, logged, (goal.target_min, goal.target_max), today)
            goal.history.append(
                HealthGoalHistory(
                    period_start=step.start,
                    period_end=step.end,
                    target_min=goal.target_min,
                    target_max=goal.target_max,
                    actual_value=None if result.actual is None else float(result.actual),
                    is_achieved=result.state in _GOOD,
                )
            )


def _steps(goal: HealthGoal, today: date) -> list[DateRange]:
    end = min(today, goal.end_date or today)
    if end < goal.start_date:
        return []
    return list(periods_in(DateRange(goal.start_date, end), goal.period))


def _evaluate(
    goal: HealthGoal, step: DateRange, logged: _Logged, targets: _Targets, today: date
) -> GoalPeriodRead:
    low, high = targets
    last = goal.end_date or step.end
    values = [
        value for day, value in logged.items() if day in step and goal.start_date <= day <= last
    ]
    is_over = step.end < today or last < today
    actual: Decimal | None
    if low is None and high is None:
        actual, state = _yes_or_no(goal.metric, values, is_over)
    else:
        numbers = [value for value in values if not isinstance(value, str)]
        adds_up = goal.period is GoalPeriod.DAILY or goal.measure is GoalMeasure.TOTAL
        actual = average_of(numbers)
        if numbers and adds_up:
            actual = total_of(numbers)
        state = _against(actual, low, high, is_over=is_over, only_grows=adds_up)
    return GoalPeriodRead(
        period_start=step.start,
        period_end=step.end,
        target_min=low,
        target_max=high,
        actual=actual,
        days_logged=len(values),
        state=state,
    )


def _yes_or_no(
    metric: HealthMetric, values: list[float | str], is_over: bool
) -> tuple[Decimal | None, HealthGoalState]:
    """A yes at least once, or never one for something best avoided."""
    state = HealthGoalState
    if not values:
        return None, state.NO_DATA
    if metric.data_type is not MetricDataType.BOOLEAN:
        return Decimal(len(values)), state.MET
    yes = sum(value == 1 for value in values)
    if metric.preferred_direction is PreferredDirection.LOWER:
        if yes:
            return Decimal(yes), state.MISSED
        return Decimal(0), state.MET if is_over else state.ON_TRACK
    if yes:
        return Decimal(yes), state.MET
    return Decimal(0), state.MISSED if is_over else state.BEHIND


def _against(
    actual: Decimal | None,
    low: float | None,
    high: float | None,
    *,
    is_over: bool,
    only_grows: bool,
) -> HealthGoalState:
    """``only_grows`` is for sums, where a reached minimum or a passed maximum is final."""
    state = HealthGoalState
    if actual is None:
        return state.NO_DATA
    is_above = high is not None and actual > Decimal(str(high))
    is_below = low is not None and actual < Decimal(str(low))
    if is_over:
        return state.MISSED if is_above or is_below else state.MET
    if is_above:
        return state.MISSED if only_grows else state.BEHIND
    if is_below:
        return state.BEHIND
    return state.MET if only_grows and high is None else state.ON_TRACK


def _to_read(goal: HealthGoal, logged: _Logged, today: date) -> HealthGoalRead:
    kept = {row.period_start: (row.target_min, row.target_max) for row in goal.history}
    now = (goal.target_min, goal.target_max)
    results = [
        _evaluate(goal, step, logged, kept.get(step.start, now), today)
        for step in _steps(goal, today)
    ]
    current = None
    if (
        results
        and results[-1].period_end >= today
        and not (goal.end_date is not None and goal.end_date < today)
    ):
        current = results.pop()
    # A week or month that the goal covered only in part would be judged unfairly.
    last = goal.end_date or today
    finished = [
        result
        for result in results
        if result.period_start >= goal.start_date and result.period_end <= last
    ]
    counted = [result for result in finished if result.state is not HealthGoalState.NO_DATA]
    met = [result for result in finished if result.state is HealthGoalState.MET]
    achieved = [period_number(result.period_start, goal.period) for result in met]
    if current is not None and current.state is HealthGoalState.MET:
        achieved.append(period_number(current.period_start, goal.period))
    return HealthGoalRead(
        id=goal.id,
        metric=metric_read(goal.metric),
        name=goal.name,
        goal_type=goal.goal_type,
        period=goal.period,
        measure=goal.measure,
        target_min=goal.target_min,
        target_max=goal.target_max,
        start_date=goal.start_date,
        end_date=goal.end_date,
        is_active=goal.is_active,
        current=current,
        finished=finished[::-1],
        met_count=len(met),
        counted=len(counted),
        success_percent=share_of(len(met), len(counted)),
        streak=streak_of(achieved, period_number(today, goal.period)),
    )
