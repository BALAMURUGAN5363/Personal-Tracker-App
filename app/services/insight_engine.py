"""Turns figures into short remarks, by fixed rules.

The engine only reads the facts it is given, so each rule can be checked on its own. It
describes what was recorded and never says why, and it gives no medical advice.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from decimal import Decimal

from app.core.constants import (
    BudgetBucket,
    BudgetStatus,
    GoalStatus,
    HealthGoalState,
    InsightArea,
    InsightLevel,
    PreferredDirection,
)
from app.core.money_utils import format_inr, format_percent, percent_of
from app.schemas.overview import FinanceFacts, HealthFacts, Insight, MetricWeek

_INFO, _GOOD = InsightLevel.INFORMATION, InsightLevel.POSITIVE
_REVIEW, _WARNING = InsightLevel.NEEDS_REVIEW, InsightLevel.WARNING
_ORDER = (_WARNING, _REVIEW, _GOOD, _INFO)

# Level, title and detail.
type _Remark = tuple[InsightLevel, str, str]


@dataclass(frozen=True, slots=True)
class InsightLimits:
    """Where each rule draws the line."""

    good_savings_percent: int = 20
    pace_change_percent: int = 15
    # Before this many days a month says too little to judge its pace.
    pace_days: int = 7
    unclassified_percent: int = 25
    finance_gap_days: int = 3
    health_gap_days: int = 3
    # Logged days out of seven before a weekly average is judged.
    metric_days: int = 3
    metric_shortfall_percent: int = 10
    streak: int = 7
    habit_percent: int = 50
    good_habit_percent: int = 80
    habit_periods: int = 4


class InsightEngine:
    def __init__(self, limits: InsightLimits | None = None) -> None:
        self._limits = limits or InsightLimits()

    def run(self, finance: FinanceFacts, health: HealthFacts) -> list[Insight]:
        """Every insight that applies, the most pressing first."""
        found = [*self.finance(finance), *self.health(health)]
        return sorted(found, key=lambda insight: _ORDER.index(insight.level))

    def finance(self, facts: FinanceFacts) -> list[Insight]:
        return [
            Insight(level=level, area=InsightArea.FINANCE, title=title, detail=detail)
            for rule in (
                self._payments,
                self._income_and_spending,
                self._budget,
                self._pace,
                self._waste,
                self._classification,
                self._money_goals,
                self._finance_gap,
            )
            for level, title, detail in rule(facts)
        ]

    def health(self, facts: HealthFacts) -> list[Insight]:
        return [
            Insight(level=level, area=InsightArea.HEALTH, title=title, detail=detail)
            for rule in (
                self._health_gap,
                self._metrics,
                self._habits,
                self._health_goals,
            )
            for level, title, detail in rule(facts)
        ]

    # --- Finance ----------------------------------------------------------------------

    def _payments(self, facts: FinanceFacts) -> Iterator[_Remark]:
        overdue = [item for item in facts.payments if item.is_overdue]
        if overdue:
            names = ", ".join(item.name for item in overdue[:3])
            more = f" and {len(overdue) - 3} more" if len(overdue) > 3 else ""
            yield (_WARNING, f"{_count(len(overdue), 'payment')} overdue", f"{names}{more}")

    def _income_and_spending(self, facts: FinanceFacts) -> Iterator[_Remark]:
        summary = facts.summary
        if not summary.income_minor:
            if summary.expenditure_minor:
                yield (
                    _INFO,
                    "No income recorded this month",
                    "Savings and percentages of income will follow once it is.",
                )
            return
        if summary.savings_minor < 0:
            yield (
                _WARNING,
                "Spending is above income",
                f"{format_inr(-summary.savings_minor)} more was spent than came in this month.",
            )
        elif (
            facts.pace.days_elapsed >= self._limits.pace_days
            and summary.savings_rate is not None
            and summary.savings_rate >= self._limits.good_savings_percent
        ):
            yield (
                _GOOD,
                "Savings are on target",
                f"{format_percent(summary.savings_rate)} of this month's income is unspent so far.",
            )

    def _budget(self, facts: FinanceFacts) -> Iterator[_Remark]:
        for line in facts.budget:
            if line.bucket is BudgetBucket.SAVINGS or line.actual_minor is None:
                continue
            used = f"{format_inr(line.actual_minor)} of {format_inr(line.allocated_minor)} used."
            if line.status is BudgetStatus.OVERSPENT:
                yield _WARNING, f"“{line.name}” is over budget", used
            elif line.status is BudgetStatus.NEAR_LIMIT:
                yield _REVIEW, f"“{line.name}” is close to its limit", used

    def _pace(self, facts: FinanceFacts) -> Iterator[_Remark]:
        pace, summary = facts.pace, facts.summary
        if pace.days_elapsed < self._limits.pace_days:
            return
        change = pace.change_percent
        if change is not None and abs(change) >= self._limits.pace_change_percent:
            word = "more" if change > 0 else "less"
            yield (
                _REVIEW if change > 0 else _GOOD,
                f"Spending is {format_percent(abs(change))} {word} than last month",
                f"{format_inr(pace.spent_minor)} against {format_inr(pace.previous_spent_minor)}"
                f" in the first {_count(pace.previous_days, 'day')} of last month.",
            )
        projected = pace.projected_minor
        if projected and pace.days_elapsed < pace.days_in_month:
            estimate = f"At this pace the month ends near {format_inr(projected)}."
            if 0 <= summary.savings_minor and 0 < summary.income_minor < projected:
                yield (
                    _REVIEW,
                    "Spending may pass income by month end",
                    f"{estimate} This is an estimate; income so far is"
                    f" {format_inr(summary.income_minor)}.",
                )
            else:
                yield _INFO, "Month-end estimate", f"{estimate} This is an estimate."

    def _waste(self, facts: FinanceFacts) -> Iterator[_Remark]:
        if facts.suspected_waste_minor:
            yield (
                _REVIEW,
                f"{format_inr(facts.suspected_waste_minor)} may have been avoidable",
                "Look through Finance, Waste and mark each expense justified or unwanted.",
            )

    def _classification(self, facts: FinanceFacts) -> Iterator[_Remark]:
        summary = facts.summary
        share = percent_of(summary.unclassified_minor, summary.expenditure_minor)
        if share is not None and share >= self._limits.unclassified_percent:
            yield (
                _REVIEW,
                f"{format_percent(share)} of spending is unclassified",
                "Mark it essential or non-essential to make the split meaningful.",
            )

    def _money_goals(self, facts: FinanceFacts) -> Iterator[_Remark]:
        for goal in facts.goals:
            if goal.status is not GoalStatus.ACTIVE:
                continue
            if goal.is_complete:
                yield (
                    _GOOD,
                    f"“{goal.name}” is fully funded",
                    f"{format_inr(goal.saved_minor)} set aside.",
                )
            elif goal.is_late:
                yield (
                    _REVIEW,
                    f"“{goal.name}” is past its date",
                    f"{format_inr(goal.remaining_minor)} still to go.",
                )
            elif goal.is_on_track is False and goal.required_monthly_minor is not None:
                yield (
                    _REVIEW,
                    f"“{goal.name}” is behind its plan",
                    f"It needs {format_inr(goal.required_monthly_minor)} a month to be on time.",
                )

    def _finance_gap(self, facts: FinanceFacts) -> Iterator[_Remark]:
        gap = facts.days_since_entry
        if gap is None:
            yield _INFO, "No transactions yet", "Press Ctrl+E to add your first expense."
        elif gap >= self._limits.finance_gap_days:
            yield (
                _INFO,
                f"No transactions dated in the last {_count(gap, 'day')}",
                "Add anything you have missed.",
            )

    # --- Health -----------------------------------------------------------------------

    def _health_gap(self, facts: HealthFacts) -> Iterator[_Remark]:
        gap = facts.days_since_entry
        if gap is None:
            yield _INFO, "No health entries yet", "Press Ctrl+H to log today."
            return
        if gap > self._limits.health_gap_days:
            yield (
                _WARNING,
                f"Nothing logged for {_count(gap - 1, 'day')}",
                "Averages and streaks only know the days you log.",
            )
        elif facts.missing_days:
            yield (
                _REVIEW,
                f"{_count(len(facts.missing_days), 'day')} without a health entry",
                "You can still fill them in under Health, Daily log.",
            )
        if facts.logging_streak.current >= self._limits.streak:
            yield (
                _GOOD,
                f"{_count(facts.logging_streak.current, 'day')} logged in a row",
                f"Your longest run is {_count(facts.logging_streak.longest, 'day')}.",
            )

    def _metrics(self, facts: HealthFacts) -> Iterator[_Remark]:
        for week in facts.weeks:
            metric, average = week.metric, week.average
            if average is None or metric.default_target is None:
                continue
            if week.days < self._limits.metric_days:
                continue
            target = Decimal(str(metric.default_target))
            higher = metric.preferred_direction is PreferredDirection.HIGHER
            margin = abs(target) * self._limits.metric_shortfall_percent / 100
            detail = f"{_figures(week, target)}, from {week.days} of the last 7 days."
            if average >= target if higher else average <= target:
                yield _GOOD, f"{metric.display_name}: weekly average on target", detail
            elif average < target - margin if higher else average > target + margin:
                word = "below" if higher else "above"
                yield _REVIEW, f"{metric.display_name}: weekly average {word} target", detail

    def _habits(self, facts: HealthFacts) -> Iterator[_Remark]:
        for habit in facts.habits:
            if habit.percent is None or habit.counted < self._limits.habit_periods:
                continue
            detail = f"Kept {habit.achieved} of {habit.counted} times in the last 30 days."
            if habit.percent >= self._limits.good_habit_percent:
                yield _GOOD, f"“{habit.name}” is going well", detail
            elif habit.percent < self._limits.habit_percent:
                yield _REVIEW, f"“{habit.name}” is often missed", detail

    def _health_goals(self, facts: HealthFacts) -> Iterator[_Remark]:
        for goal in facts.goals:
            if not goal.is_active or goal.current is None:
                continue
            unit = goal.period.value
            if goal.streak.current >= 3:
                yield (
                    _GOOD,
                    f"Goal “{goal.name}” keeps being met",
                    f"{goal.streak.current} {unit} periods in a row.",
                )
            elif goal.finished and goal.finished[0].state is HealthGoalState.MISSED:
                yield (
                    _REVIEW,
                    f"Goal “{goal.name}” was missed",
                    f"The last finished {unit} period did not reach it.",
                )


def _count(number: int, noun: str) -> str:
    return f"{number} {noun}{'' if number == 1 else 's'}"


def _figures(week: MetricWeek, target: Decimal) -> str:
    unit = f" {week.metric.unit}" if week.metric.unit else ""
    assert week.average is not None
    return f"{_plain(week.average)}{unit} against {_plain(target)}{unit}"


def _plain(value: Decimal) -> str:
    if abs(value) >= 1_000:
        return f"{value:,.0f}"
    text = f"{value:.2f}"
    return text.rstrip("0").rstrip(".")
