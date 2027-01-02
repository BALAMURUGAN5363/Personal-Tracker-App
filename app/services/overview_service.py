"""The daily home screen: money and health side by side.

Every figure comes from the service that owns it, so the overview always agrees with the
page the figure is from. Reading it changes nothing.
"""

from __future__ import annotations

from datetime import date, timedelta

from app.core.constants import GoalStatus, MetricKey, PreferredDirection
from app.core.date_utils import DateRange, month_range
from app.schemas.health import CorrelationRead, HabitRead
from app.schemas.overview import (
    FinanceFacts,
    HabitProgress,
    HealthFacts,
    MetricWeek,
    Overview,
)
from app.services.finance import FinanceServices
from app.services.finance.recurring_service import REMIND_DAYS_AHEAD
from app.services.health import HealthServices
from app.services.health.analytics_service import correlation, strength_text
from app.services.health.values import share_of
from app.services.insight_engine import InsightEngine

# How far back to look for days without an entry, and for links.
MISSING_DAYS = 14
HABIT_DAYS = 30
LINK_DAYS = 90
OUTSIDE_FOOD = "Dining Out"
# Title, the spending category (or all of it), the metric, and how days were paired.
LINKS = (
    (
        "Outside food and meal regularity",
        OUTSIDE_FOOD,
        MetricKey.MEAL_REGULARITY,
        f"A day's spending in {OUTSIDE_FOOD} with that day's rating",
    ),
    (
        "Outside food and calories",
        OUTSIDE_FOOD,
        MetricKey.CALORIES,
        f"A day's spending in {OUTSIDE_FOOD} with that day's intake",
    ),
    ("Spending and mood", None, MetricKey.MOOD, "A day's spending with that day's mood"),
)


class OverviewService:
    def __init__(
        self,
        finance: FinanceServices,
        health: HealthServices,
        engine: InsightEngine | None = None,
    ) -> None:
        self._finance = finance
        self._health = health
        self._engine = engine or InsightEngine()

    def overview(self, *, today: date | None = None) -> Overview:
        today = today or date.today()
        month = month_range(today)
        finance = self._finance_facts(today, month)
        health = self._health_facts(today)
        return Overview(
            day=today,
            month_start=month.start,
            month_end=month.end,
            summary=finance.summary,
            pace=finance.pace,
            entry=self._health.entries.on(today),
            habits=self._habits(today),
            payments=finance.payments,
            payments_minor=sum(item.amount_minor for item in finance.payments),
            goals=[
                goal
                for goal in finance.goals
                if goal.status is GoalStatus.ACTIVE and not goal.is_complete
            ],
            health_goals=[g for g in health.goals if g.is_active and g.current is not None],
            missing_days=health.missing_days[::-1],
            days_since_finance_entry=finance.days_since_entry,
            insights=self._engine.run(finance, health),
            links=self.links(today=today),
        )

    def links(self, *, today: date | None = None) -> list[CorrelationRead]:
        """Spending beside health over the last months. Show ``CAUSATION_NOTE`` with these.

        A day without spending counts as zero, but only since the first transaction.
        """
        today = today or date.today()
        tracked = self._finance.cashflow.entry_span(today)
        found = []
        for title, category, metric_key, pairing in LINKS:
            pairs: list[tuple[float, float]] = []
            if tracked is not None:
                start = max(tracked.start, today - timedelta(days=LINK_DAYS - 1))
                period = DateRange(start, today)
                spent = self._finance.cashflow.daily_spending(period, category)
                pairs = [
                    (spent.get(day, 0), value)
                    for day, value in self._health.analytics.daily(metric_key, period).items()
                ]
            coefficient = correlation(pairs)
            found.append(
                CorrelationRead(
                    title=title,
                    pairing=pairing,
                    days=len(pairs),
                    coefficient=coefficient,
                    strength=strength_text(coefficient, len(pairs)),
                )
            )
        return found

    def _finance_facts(self, today: date, month: DateRange) -> FinanceFacts:
        services = self._finance
        tracked = services.cashflow.entry_span(today)
        return FinanceFacts(
            summary=services.cashflow.summary(month),
            pace=services.comparison.month_to_date(today=today),
            budget=services.budget.peek(today).lines,
            suspected_waste_minor=services.waste.analyse(month).suspected_minor,
            payments=services.recurring.reminders(
                today=today, until=max(month.end, today + timedelta(days=REMIND_DAYS_AHEAD))
            ),
            goals=services.savings.goals(today=today),
            days_since_entry=None if tracked is None else (today - tracked.end).days,
        )

    def _health_facts(self, today: date) -> HealthFacts:
        services = self._health
        week = DateRange(today - timedelta(days=6), today)
        recent = DateRange(today - timedelta(days=MISSING_DAYS), today)
        weeks = []
        for metric in services.metrics.metrics(active_only=True):
            aims = metric.preferred_direction is not PreferredDirection.NEUTRAL
            if metric.is_numeric and aims and metric.default_target is not None:
                stats = services.analytics.stats(metric.metric_key, week)
                weeks.append(
                    MetricWeek(metric=metric, average=stats.average, days=stats.days_logged)
                )
        last = services.analytics.last_entry(until=today)
        return HealthFacts(
            weeks=weeks,
            habits=services.habits.consistency(
                DateRange(today - timedelta(days=HABIT_DAYS - 1), today), today=today
            ),
            goals=services.goals.goals(today=today),
            logging_streak=services.analytics.logging_streak(today=today),
            missing_days=services.analytics.summary(recent, today=today).missing_days,
            days_since_entry=None if last is None else (today - last).days,
        )

    def _habits(self, today: date) -> HabitProgress:
        habits = [
            habit
            for habit in self._health.habits.habits(today=today, active_only=True)
            if habit.start_date <= today
        ]
        done = sum(is_reached(habit) for habit in habits)
        return HabitProgress(
            habits=habits, done=done, total=len(habits), percent=share_of(done, len(habits))
        )


def is_reached(habit: HabitRead) -> bool:
    """Whether the habit is done for its current day, week or month."""
    return habit.done_in_period >= habit.target_count
