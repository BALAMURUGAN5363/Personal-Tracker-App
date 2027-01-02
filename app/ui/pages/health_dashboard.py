"""The datasheet's health figures, trend charts and habit consistency for one period."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from PySide6.QtGui import QResizeEvent
from PySide6.QtWidgets import QGridLayout

from app.core.constants import MetricKey
from app.core.date_utils import DateRange
from app.core.money_utils import format_percent
from app.schemas.health import HabitConsistency, HealthSummary, MetricRead
from app.services.health import HealthServices
from app.ui.components.chart_widget import BarRow
from app.ui.components.health_charts import MetricTrendChart, ShareBars
from app.ui.components.summary_card import SummaryCard
from app.ui.labels import PERIOD_UNIT, count, format_date, format_number
from app.ui.pages.planning_page import CARD_COLUMNS, PlanningPage
from app.ui.styles.tokens import Tokens

TWO_COLUMN_WIDTH = 860
# Title and metric of each card, as named in the datasheet.
CARDS = {
    "weight": ("Average weight (kg)", MetricKey.WEIGHT),
    "sleep": ("Average sleep (hrs)", MetricKey.SLEEP),
    "total_steps": ("Total steps", MetricKey.STEPS),
    "daily_steps": ("Average daily steps", MetricKey.STEPS),
    "active_days": ("Days with 8,000+ steps", MetricKey.STEPS),
    "water": ("Average water (L)", MetricKey.WATER),
    "workout": ("Total workout (min)", MetricKey.WORKOUT_MIN),
    "calories": ("Average calories intake", MetricKey.CALORIES),
    "mood": ("Average mood (1-5)", MetricKey.MOOD),
}
CHARTS = {
    MetricKey.SLEEP: "Sleep",
    MetricKey.WATER: "Hydration",
    MetricKey.STEPS: "Activity",
    MetricKey.WEIGHT: "Weight",
    MetricKey.MOOD: "Mood",
    MetricKey.WORKOUT_MIN: "Workout",
}


def consistency_bars(habits: list[HabitConsistency]) -> list[BarRow]:
    return [
        BarRow(
            habit.name,
            float((habit.percent or Decimal(0)) / 100),
            format_percent(habit.percent),
            f"{habit.achieved} of {count(habit.counted, PERIOD_UNIT[habit.period])}",
        )
        for habit in habits
    ]


def choice_bars(counts: dict[str, int]) -> list[BarRow]:
    """Days for each choice, the most frequent first."""
    highest = max(counts.values(), default=0)
    ordered = sorted(counts.items(), key=lambda item: -item[1])
    return [BarRow(name, days / highest, count(days, "day")) for name, days in ordered]


class HealthDashboard(PlanningPage[HealthServices]):
    def __init__(self, services: HealthServices, tokens: Tokens) -> None:
        super().__init__(services, tokens)
        self.summary: HealthSummary | None = None
        self.note = self._hint()
        self.content.addWidget(self.note)
        self.cards = {key: SummaryCard(title) for key, (title, _) in CARDS.items()}
        self._card_grid = QGridLayout()
        self._card_grid.setSpacing(12)
        for column in range(CARD_COLUMNS):
            self._card_grid.setColumnStretch(column, 1)
        self.content.addLayout(self._card_grid)

        self.charts = {key: MetricTrendChart(title, tokens) for key, title in CHARTS.items()}
        self.workouts = ShareBars("Workout types", "No workouts in this period", tokens)
        self.habits = ShareBars(
            "Habit consistency", "No habits yet. Add one under Habits and goals", tokens
        )
        self._chart_grid = QGridLayout()
        self._chart_grid.setSpacing(12)
        self.content.addLayout(self._chart_grid)
        self.content.addStretch(1)
        self._shown: set[str] = set(MetricKey)
        self._arrange()

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._arrange()

    def _arrange(self) -> None:
        """Lay out what is switched on, without gaps for hidden metrics."""
        position = 0
        for key, card in self.cards.items():
            visible = CARDS[key][1] in self._shown
            if visible:
                self._card_grid.addWidget(card, position // CARD_COLUMNS, position % CARD_COLUMNS)
                position += 1
            card.setVisible(visible)
        columns = 2 if self.width() >= TWO_COLUMN_WIDTH else 1
        position = 0
        widgets = [(key, chart) for key, chart in self.charts.items()]
        for metric_key, chart in (
            *widgets,
            (MetricKey.WORKOUT_TYPE, self.workouts),
            (None, self.habits),
        ):
            visible = metric_key is None or metric_key in self._shown
            if visible:
                self._chart_grid.addWidget(chart, position // columns, position % columns)
                position += 1
            chart.setVisible(visible)
        self._chart_grid.setColumnStretch(0, 1)
        self._chart_grid.setColumnStretch(1, columns - 1)

    def set_theme(self, tokens: Tokens) -> None:
        super().set_theme(tokens)
        for chart in (*self.charts.values(), self.workouts, self.habits):
            chart.set_theme(tokens)

    def refresh(self, period: DateRange) -> None:
        analytics = self._services.analytics
        metrics = {m.metric_key: m for m in self._services.metrics.metrics(active_only=True)}
        shown = set(metrics)
        if shown != self._shown:
            self._shown = shown
            self._arrange()
        self.summary = analytics.summary(period)
        self._show_cards(self.summary, metrics)
        self._show_note(self.summary, period)
        for key, chart in self.charts.items():
            if key in metrics:
                chart.set_trend(metrics[key], analytics.trend(key, period))
        if MetricKey.WORKOUT_TYPE in metrics:
            stats = analytics.stats(MetricKey.WORKOUT_TYPE, period)
            self.workouts.set_bars(choice_bars(stats.counts))
        self.habits.set_bars(consistency_bars(self._services.habits.consistency(period)))

    def _show_cards(self, data: HealthSummary, metrics: dict[str, MetricRead]) -> None:
        for key, value in (
            ("weight", data.average_weight_kg),
            ("sleep", data.average_sleep_hrs),
            ("daily_steps", data.average_daily_steps),
            ("water", data.average_water_l),
            ("calories", data.average_calories_intake),
            ("mood", data.average_mood),
        ):
            rolling = data.rolling[CARDS[key][1]]
            self.cards[key].show_value(
                format_number(value),
                f"7 days {format_number(rolling.last_7)}"
                f" · 30 days {format_number(rolling.last_30)}",
            )
        self.cards["total_steps"].show_value(
            format_number(data.total_steps), "Across the days logged"
        )
        self.cards["active_days"].title.setText(
            f"Days with {format_number(data.steps_target)}+ steps"
        )
        self.cards["active_days"].show_value(
            format_number(data.days_at_steps_target),
            "Target from the Steps metric",
        )
        self.cards["workout"].show_value(
            format_number(data.total_workout_min), "Across the days logged"
        )

    def _show_note(self, data: HealthSummary, period: DateRange) -> None:
        if not data.days_logged:
            self.note.setText("Nothing logged in this period. Press Ctrl+H to log a day.")
            return
        missing = len(data.missing_days)
        text = f"{count(data.days_logged, 'day')} logged"
        text += f", {missing} missing." if missing else ", none missing."
        last = min(period.end, date.today())
        self.note.setText(
            f"{text} Averages use only the days with a value."
            f" The last 7 and 30 days end on {format_date(last)}."
        )
