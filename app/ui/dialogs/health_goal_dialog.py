"""Add or edit a target for a health metric."""

from __future__ import annotations

from datetime import date

from PySide6.QtWidgets import QCheckBox, QHBoxLayout, QLineEdit, QWidget

from app.core.constants import (
    ChartType,
    GoalMeasure,
    GoalPeriod,
    HealthGoalType,
    MetricDataType,
)
from app.core.date_utils import add_months
from app.schemas.common import validated
from app.schemas.health import HealthGoalInput, HealthGoalRead, MetricRead
from app.services.health import HealthServices
from app.ui import labels
from app.ui.components.inputs import ChoiceBox, DateEdit
from app.ui.dialogs.form_dialog import FormDialog
from app.ui.dialogs.metric_dialog import plain_number, read_number


class HealthGoalDialog(FormDialog):
    def __init__(
        self,
        services: HealthServices,
        goal: HealthGoalRead | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__("Edit health goal" if goal else "Add health goal", parent)
        self._services = services
        self._goal = goal
        metrics = services.metrics.metrics(active_only=True)
        if goal is not None and goal.metric.id not in {metric.id for metric in metrics}:
            metrics.append(goal.metric)
        self._metrics = metrics
        self.metric_choice = ChoiceBox(
            [(labels.metric_title(metric), metric) for metric in metrics]
        )
        self.kind = ChoiceBox()
        self.lowest, self.highest = QLineEdit(), QLineEdit()
        self.period = ChoiceBox(labels.options(labels.GOAL_PERIOD))
        self.measure = ChoiceBox(labels.options(labels.GOAL_MEASURE))
        self.start = DateEdit()
        self.has_end = QCheckBox("Ends on")
        self.end = DateEdit(add_months(date.today(), 3))
        self.end.setEnabled(False)
        self.has_end.toggled.connect(self.end.setEnabled)
        ending = QHBoxLayout()
        ending.addWidget(self.has_end)
        ending.addWidget(self.end, stretch=1)
        self.name = QLineEdit()
        self.name.setMaxLength(120)
        self.name.setPlaceholderText("Optional: made from the target")
        self.form.addRow("Metric", self.metric_choice)
        self.form.addRow("Aim for", self.kind)
        self.form.addRow("Lowest", self.lowest)
        self.form.addRow("Highest", self.highest)
        self.form.addRow("How often", self.period)
        self.form.addRow("Checked against", self.measure)
        self.form.addRow("Starts on", self.start)
        self.form.addRow("", ending)
        self.form.addRow("Name", self.name)
        self.metric_choice.currentIndexChanged.connect(self._on_metric)
        self.kind.currentIndexChanged.connect(self._show_rows)
        self.period.currentIndexChanged.connect(self._show_rows)
        self._on_metric()
        if goal is not None:
            self._load(goal)

    def _load(self, goal: HealthGoalRead) -> None:
        metric = next(m for m in self._metrics if m.id == goal.metric.id)
        self.metric_choice.set_value(metric)
        self.kind.set_value(goal.goal_type)
        self.lowest.setText(plain_number(goal.target_min))
        self.highest.setText(plain_number(goal.target_max))
        self.period.set_value(goal.period)
        self.measure.set_value(goal.measure)
        for fixed in (self.metric_choice, self.period, self.measure):
            fixed.setEnabled(False)
        self.start.set_day(goal.start_date)
        self.has_end.setChecked(goal.end_date is not None)
        if goal.end_date is not None:
            self.end.set_day(goal.end_date)
        self.name.setText(goal.name)
        self._show_rows()

    def _on_metric(self) -> None:
        metric: MetricRead = self.metric_choice.value()
        kinds = labels.options(labels.HEALTH_GOAL_TYPE)
        if not metric.is_numeric:
            kinds = [kind for kind in kinds if kind[1] is HealthGoalType.BOOLEAN]
        self.kind.set_options(kinds)
        adds_up = metric.chart_type is ChartType.BAR
        self.measure.set_value(GoalMeasure.TOTAL if adds_up else GoalMeasure.AVERAGE)
        self._show_rows()

    def _show_rows(self) -> None:
        kind = self.kind.value()
        types = HealthGoalType
        self.form.setRowVisible(self.lowest, kind in (types.MINIMUM, types.RANGE))
        self.form.setRowVisible(self.highest, kind in (types.MAXIMUM, types.RANGE))
        metric: MetricRead = self.metric_choice.value()
        self.form.setRowVisible(
            self.measure,
            kind is not types.BOOLEAN
            and self.period.value() is not GoalPeriod.DAILY
            and metric.data_type is not MetricDataType.RATING,
        )

    def _submit(self) -> tuple[str, bool]:
        metric: MetricRead = self.metric_choice.value()
        kind, period = self.kind.value(), self.period.value()
        types = HealthGoalType
        low = high = None
        if kind in (types.MINIMUM, types.RANGE):
            low = read_number(self.lowest, "Lowest")
        if kind in (types.MAXIMUM, types.RANGE):
            high = read_number(self.highest, "Highest")
        target = labels.goal_target(kind, low, high, metric.unit)
        data = validated(
            HealthGoalInput,
            metric_id=metric.id,
            name=self.name.text().strip()
            or f"{metric.display_name}: {target.lower()} {labels.GOAL_PERIOD[period].lower()}",
            goal_type=kind,
            period=period,
            measure=self._measure(metric),
            target_min=low,
            target_max=high,
            start_date=self.start.day(),
            end_date=self.end.day() if self.has_end.isChecked() else None,
        )
        if self._goal is None:
            self._services.goals.create(data)
            return f"Added “{data.name}”", False
        self._services.goals.update(self._goal.id, data)
        return f"Updated “{data.name}”", False

    def _measure(self, metric: MetricRead) -> GoalMeasure:
        if self._goal is not None:
            return self._goal.measure
        if self.form.isRowVisible(self.measure):
            measure: GoalMeasure = self.measure.value()
            return measure
        return GoalMeasure.AVERAGE
