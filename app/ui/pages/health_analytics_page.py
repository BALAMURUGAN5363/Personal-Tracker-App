"""One metric in depth, compared with another period, and the list of metrics."""

from __future__ import annotations

from decimal import Decimal

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QLabel

from app.core.constants import ChartType, MetricDataType
from app.core.date_utils import DatePreset, DateRange, previous_period, year_earlier
from app.core.money_utils import format_percent
from app.schemas.health import MetricComparison, MetricRead, MetricStats, Streak
from app.services.health import HealthServices
from app.services.health.analytics_service import CAUSATION_NOTE
from app.ui import labels
from app.ui.components.date_filter import DateFilter
from app.ui.components.health_charts import MetricTrendChart, ShareBars
from app.ui.components.inputs import ChoiceBox
from app.ui.components.record_table import RecordTable, TableColumn
from app.ui.components.summary_card import set_tone
from app.ui.dialogs.metric_dialog import MetricDialog
from app.ui.pages.finance_dashboard import clear_grid
from app.ui.pages.health_dashboard import choice_bars
from app.ui.pages.planning_page import PlanningPage, button
from app.ui.styles.tokens import Tokens

PREVIOUS, LAST_YEAR, CHOSEN = "previous", "last_year", "chosen"
_RIGHT = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter


def adds_up(metric: MetricRead) -> bool:
    """Whether a total means something: steps do, a weight or a rating does not."""
    return metric.is_numeric and metric.chart_type is ChartType.BAR


def _range_text(period: DateRange) -> str:
    start = labels.format_date(period.start)
    return start if period.days == 1 else f"{start} – {labels.format_date(period.end)}"


def _streak_text(streak: Streak) -> tuple[str, str]:
    return labels.count(streak.current, "day"), f"Longest {labels.count(streak.longest, 'day')}"


def _limits(metric: MetricRead) -> str:
    if metric.options:
        return ", ".join(metric.options)
    low, high = metric.min_value, metric.max_value
    if low is not None and high is not None:
        return f"{labels.format_number(low)} to {labels.format_number(high)}"
    if low is not None:
        return f"{labels.format_number(low)} or more"
    return "" if high is None else f"{labels.format_number(high)} or less"


class HealthAnalyticsPage(PlanningPage[HealthServices]):
    def __init__(self, services: HealthServices, tokens: Tokens) -> None:
        super().__init__(services, tokens)
        self._period: DateRange | None = None
        picker = QHBoxLayout()
        picker.setSpacing(8)
        self.metric_choice = ChoiceBox()
        self.metric_choice.setMinimumContentsLength(20)
        self.metric_choice.setAccessibleName("Metric")
        self.against = ChoiceBox(
            [
                ("Previous period", PREVIOUS),
                ("Same dates last year", LAST_YEAR),
                ("Another period", CHOSEN),
            ]
        )
        self.against.setMinimumContentsLength(18)
        self.against.setAccessibleName("Compare with")
        self.other = DateFilter(DatePreset.PREVIOUS_MONTH)
        for widget in (QLabel("Metric"), self.metric_choice, QLabel("Compare with"), self.against):
            picker.addWidget(widget)
        picker.addWidget(self.other)
        picker.addStretch(1)
        self.content.addLayout(picker)

        self.cards = self._add_cards(
            {
                "average": "Average",
                "last_7": "Last 7 days",
                "last_30": "Last 30 days",
                "logged": "Days logged",
                "target": "Target streak",
                "logging": "Logging streak",
            }
        )
        self.trend = MetricTrendChart("", tokens)
        self.share = ShareBars("Days for each answer", "Nothing logged in this period", tokens)
        self.content.addWidget(self.trend)
        self.content.addWidget(self.share)

        comparison = self._add_section("Period comparison")
        self.comparison_grid = QGridLayout()
        self.comparison_grid.setHorizontalSpacing(24)
        self.comparison_grid.setVerticalSpacing(6)
        self.comparison_grid.setColumnStretch(0, 1)
        comparison.addLayout(self.comparison_grid)
        self.comparison_note = self._hint()
        comparison.addWidget(self.comparison_note)

        links = self._add_section("Possible links")
        self.links_grid = QGridLayout()
        self.links_grid.setHorizontalSpacing(24)
        self.links_grid.setVerticalSpacing(6)
        self.links_grid.setColumnStretch(0, 1)
        links.addLayout(self.links_grid)
        self.links_note = self._hint(CAUSATION_NOTE)
        links.addWidget(self.links_note)

        self._build_manager()
        self.content.addStretch(1)
        self.metric_choice.currentIndexChanged.connect(self._show)
        self.against.currentIndexChanged.connect(self._show)
        self.other.period_changed.connect(self._show)
        self.other.hide()

    def _build_manager(self) -> None:
        manager = self._add_section("Metrics you track", button("Add metric", self.new_metric))
        self.metrics: RecordTable[MetricRead] = RecordTable(
            [
                TableColumn("Metric", 160, lambda m: labels.metric_title(m)),
                TableColumn("Group", 95, lambda m: m.category),
                TableColumn("Type", 120, lambda m: labels.DATA_TYPE[m.data_type]),
                TableColumn("Allowed", 130, _limits),
                TableColumn(
                    "Target",
                    80,
                    lambda m: (
                        "" if m.default_target is None else labels.format_number(m.default_target)
                    ),
                    is_amount=True,
                ),
                TableColumn("Logged", 80, lambda m: str(m.days_logged), is_amount=True),
                TableColumn("Shown", 75, lambda m: "Yes" if m.is_active else "Hidden"),
            ],
            "No metrics",
            max_rows=14,
        )
        manager.addWidget(self.metrics)
        actions = QHBoxLayout()
        actions.addWidget(
            self._hint("Hiding a metric keeps what you logged. Built-in ones cannot be deleted."),
            stretch=1,
        )
        self.hide_button = button("Hide", self.toggle_metric)
        self.edit_button = button("Edit", self.edit_metric)
        self.delete_button = button("Delete", self.delete_metric)
        for item in (self.hide_button, self.edit_button, self.delete_button):
            actions.addWidget(item)
        manager.addLayout(actions)
        self.metrics.selection_changed.connect(self._show_actions)
        self.metrics.activated_row.connect(self.edit_metric)
        self._show_actions()

    def set_theme(self, tokens: Tokens) -> None:
        super().set_theme(tokens)
        self.trend.set_theme(tokens)
        self.share.set_theme(tokens)

    # --- Showing ----------------------------------------------------------------------

    def refresh(self, period: DateRange) -> None:
        self._period = period
        metrics = self._services.metrics.metrics()
        self._by_id = {metric.id: metric for metric in metrics}
        self.metric_choice.set_options(
            [(labels.metric_title(m), m.id) for m in metrics if m.is_active]
        )
        self.metrics.set_records(metrics, lambda metric: metric.id)
        self._show()

    def other_period(self) -> DateRange:
        assert self._period is not None
        if self.against.value() == PREVIOUS:
            return previous_period(self._period)
        if self.against.value() == LAST_YEAR:
            return year_earlier(self._period)
        return self.other.period()

    def _show(self) -> None:
        self.other.setVisible(self.against.value() == CHOSEN)
        metric = self._by_id.get(self.metric_choice.value()) if self._period else None
        self._show_links()
        if metric is None or self._period is None:
            return
        analytics, key = self._services.analytics, metric.metric_key
        result = analytics.compare(key, self._period, self.other_period())
        self._show_cards(metric, result.current)
        self.trend.setVisible(metric.is_numeric and metric.chart_type is not ChartType.NONE)
        self.share.setVisible(metric.chart_type is ChartType.PIE)
        self.trend.set_metric_title(metric)
        if metric.is_numeric:
            self.trend.set_trend(metric, analytics.trend(key, self._period))
        self.share.set_bars(choice_bars(result.current.counts))
        self._show_comparison(metric, result)

    def _show_cards(self, metric: MetricRead, stats: MetricStats) -> None:
        analytics = self._services.analytics
        assert self._period is not None
        has_average = metric.is_numeric or metric.data_type is MetricDataType.BOOLEAN
        not_a_number = "" if has_average else "Not a number"
        points = analytics.trend(metric.metric_key, self._period)
        last = points[-1] if points else None
        until = f"Up to {labels.format_date(last.day)}" if last else ""
        for key, value, caption in (
            ("average", stats.average, "Of the days logged"),
            ("last_7", last and last.average_7, until),
            ("last_30", last and last.average_30, until),
        ):
            self.cards[key].show_value(
                labels.metric_average(metric, value), not_a_number or caption
            )
        self.cards["logged"].show_value(str(stats.days_logged), _range_text(self._period))
        self.cards["logging"].show_value(*_streak_text(analytics.logging_streak()))
        target = analytics.target_streak(metric.metric_key)
        if target is None:
            self.cards["target"].show_value("N/A", "No target to reach")
        else:
            self.cards["target"].show_value(*_streak_text(target))

    def _show_comparison(self, metric: MetricRead, result: MetricComparison) -> None:
        grid, current, other = self.comparison_grid, result.current, result.other
        clear_grid(grid)
        rows: list[tuple[str, str, str]] = []

        def number(name: str, now: Decimal | None, then: Decimal | None) -> None:
            unit = metric.unit
            rows.append((name, labels.with_unit(now, unit), labels.with_unit(then, unit)))

        if metric.is_numeric:
            number("Average", current.average, other.average)
            if adds_up(metric):
                number("Total", current.total, other.total)
            number("Lowest", current.lowest, other.lowest)
            number("Highest", current.highest, other.highest)
        for name in dict.fromkeys([*current.counts, *other.counts]):
            rows.append(
                (
                    name,
                    labels.count(current.counts.get(name, 0), "day"),
                    labels.count(other.counts.get(name, 0), "day"),
                )
            )
        rows.append(("Days logged", str(current.days_logged), str(other.days_logged)))
        assert self._period is not None
        header = ("", _range_text(self._period), _range_text(self.other_period()))
        for row, texts in enumerate([header, *rows]):
            for column, text in enumerate(texts):
                label = QLabel(text)
                if row == 0:
                    label.setObjectName("hint")
                if column:
                    label.setAlignment(_RIGHT)
                grid.addWidget(label, row, column)
        self._show_change(metric, result)

    def _show_change(self, metric: MetricRead, result: MetricComparison) -> None:
        set_tone(self.comparison_note, None)
        if not metric.is_numeric and metric.data_type is not MetricDataType.BOOLEAN:
            self.comparison_note.setText("")
        elif result.change is None:
            self.comparison_note.setText("Change in average: N/A, as one period has no values.")
        elif not result.change:
            self.comparison_note.setText("The average has not changed.")
        else:
            words = f"The average is {'up' if result.change > 0 else 'down'}"
            if metric.is_numeric:
                words += f" {labels.with_unit(abs(result.change), metric.unit)}"
            percent = result.change_percent
            share = format_percent(None if percent is None else abs(percent))
            words += f" ({share})"
            if result.is_better is not None:
                words += ", which is better" if result.is_better else ", which is worse"
                set_tone(self.comparison_note, "good" if result.is_better else "warn")
            self.comparison_note.setText(f"{words}.")

    def _show_links(self) -> None:
        clear_grid(self.links_grid)
        if self._period is None:
            return
        row = 0
        for link in self._services.analytics.correlations(self._period):
            r = "N/A" if link.coefficient is None else f"{link.coefficient:+}"
            texts = (link.title, f"r = {r}", link.strength, labels.count(link.days, "day"))
            for column, text in enumerate(texts):
                self.links_grid.addWidget(QLabel(text), row, column)
            self.links_grid.addWidget(self._hint(link.pairing), row + 1, 0, 1, 4)
            row += 2

    # --- Metrics ----------------------------------------------------------------------

    def _show_actions(self) -> None:
        metric = self.metrics.current()
        self.hide_button.setEnabled(metric is not None)
        self.edit_button.setEnabled(metric is not None)
        self.delete_button.setEnabled(metric is not None and not metric.is_system)
        self.hide_button.setText("Show" if metric and not metric.is_active else "Hide")

    def new_metric(self) -> MetricDialog:
        return self._open(MetricDialog(self._services, parent=self))

    def edit_metric(self) -> MetricDialog | None:
        metric = self.metrics.current()
        return self._open(MetricDialog(self._services, metric, self)) if metric else None

    def toggle_metric(self) -> None:
        metric = self.metrics.current()
        if metric is not None:
            self._run(
                lambda: self._services.metrics.set_active(metric.id, not metric.is_active),
                f"“{metric.display_name}” is {'hidden' if metric.is_active else 'shown again'}",
            )

    def delete_metric(self) -> None:
        metric = self.metrics.current()
        if metric is not None:
            self._delete(self._services.metrics.delete, metric.id, metric.display_name)
