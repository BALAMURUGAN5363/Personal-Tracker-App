"""Add a metric to track, or edit one."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation

from PySide6.QtWidgets import QLineEdit, QWidget

from app.core.constants import NUMERIC_TYPES, MetricDataType, PreferredDirection
from app.core.exceptions import ValidationError
from app.schemas.common import validated
from app.schemas.health import CHARTS_FOR, MetricInput, MetricRead
from app.services.health import HealthServices
from app.ui import labels
from app.ui.components.inputs import ChoiceBox
from app.ui.dialogs.form_dialog import FormDialog


def read_number(edit: QLineEdit, name: str) -> Decimal | None:
    """The number typed, or ``None`` if blank."""
    text = edit.text().strip().replace(",", "")
    if not text:
        return None
    try:
        number = Decimal(text)
    except InvalidOperation:
        number = Decimal("NaN")
    if not number.is_finite():
        raise ValidationError(f"{name}: “{edit.text().strip()}” is not a number")
    return number


def plain_number(value: float | None) -> str:
    """A number as the user would type it."""
    return "" if value is None else f"{Decimal(str(value)).normalize():f}"


class MetricDialog(FormDialog):
    def __init__(
        self,
        services: HealthServices,
        metric: MetricRead | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__("Edit metric" if metric else "Add metric", parent)
        self._services = services
        self._metric = metric
        self.name = QLineEdit()
        self.name.setMaxLength(80)
        self.category = QLineEdit("Custom")
        self.category.setMaxLength(50)
        self.kind = ChoiceBox(labels.options(labels.DATA_TYPE))
        self.unit = QLineEdit()
        self.unit.setMaxLength(20)
        self.unit.setPlaceholderText("Optional, such as mg")
        self.choices = QLineEdit()
        self.choices.setPlaceholderText("Separated by commas")
        self.lowest, self.highest, self.target = QLineEdit(), QLineEdit(), QLineEdit()
        for edit in (self.lowest, self.highest, self.target):
            edit.setPlaceholderText("Optional")
        self.direction = ChoiceBox(labels.options(labels.DIRECTION))
        self.chart = ChoiceBox()
        self.form.addRow("Name", self.name)
        self.form.addRow("Group", self.category)
        self.form.addRow("Type", self.kind)
        self.form.addRow("Unit", self.unit)
        self.form.addRow("Choices", self.choices)
        self.form.addRow("Lowest allowed", self.lowest)
        self.form.addRow("Highest allowed", self.highest)
        self.form.addRow("Which is better", self.direction)
        self.form.addRow("Daily target", self.target)
        self.form.addRow("Chart", self.chart)
        self.kind.currentIndexChanged.connect(self._show_rows)
        if metric is not None:
            self._load(metric)
        self._show_rows()

    def _load(self, metric: MetricRead) -> None:
        self.name.setText(metric.display_name)
        self.category.setText(metric.category)
        self.kind.set_value(metric.data_type)
        self.kind.setEnabled(not metric.is_system and not metric.days_logged)
        self.unit.setText(metric.unit or "")
        self.unit.setEnabled(not metric.is_system)
        self.choices.setText(", ".join(metric.options))
        self.lowest.setText(plain_number(metric.min_value))
        self.highest.setText(plain_number(metric.max_value))
        self.target.setText(plain_number(metric.default_target))
        self.direction.set_value(metric.preferred_direction)
        self._show_rows()
        self.chart.set_value(metric.chart_type)

    def _show_rows(self) -> None:
        kind = self.kind.value()
        is_number = kind in NUMERIC_TYPES
        for row in (self.lowest, self.highest, self.target):
            self.form.setRowVisible(row, is_number)
        self.form.setRowVisible(self.unit, is_number)
        self.form.setRowVisible(self.choices, kind is MetricDataType.CATEGORY)
        self.form.setRowVisible(self.direction, is_number or kind is MetricDataType.BOOLEAN)
        is_rating = kind is MetricDataType.RATING
        self.lowest.setPlaceholderText("1" if is_rating else "Optional")
        self.highest.setPlaceholderText("5" if is_rating else "Optional")
        self.chart.set_options([(labels.CHART_TYPE[chart], chart) for chart in CHARTS_FOR[kind]])

    def _submit(self) -> tuple[str, bool]:
        kind = self.kind.value()
        is_number = kind in NUMERIC_TYPES
        is_directed = is_number or kind is MetricDataType.BOOLEAN
        choices = self.choices.text().split(",") if kind is MetricDataType.CATEGORY else []
        data = validated(
            MetricInput,
            display_name=self.name.text(),
            category=self.category.text(),
            data_type=kind,
            unit=self.unit.text() if is_number else None,
            options=tuple(choice for choice in choices if choice.strip()),
            min_value=read_number(self.lowest, "Lowest allowed") if is_number else None,
            max_value=read_number(self.highest, "Highest allowed") if is_number else None,
            default_target=read_number(self.target, "Daily target") if is_number else None,
            preferred_direction=(
                self.direction.value() if is_directed else PreferredDirection.NEUTRAL
            ),
            chart_type=self.chart.value(),
        )
        if self._metric is None:
            self._services.metrics.create(data)
            return f"Added “{data.display_name}”", False
        self._services.metrics.update(self._metric.id, data)
        return f"Updated “{data.display_name}”", False
