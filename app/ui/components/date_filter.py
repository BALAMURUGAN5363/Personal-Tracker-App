"""The period picker shared by the finance and health views."""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QWidget

from app.core.date_utils import DatePreset, DateRange, resolve_preset
from app.ui.components.inputs import ChoiceBox, DateEdit
from app.ui.labels import format_date


class DateFilter(QWidget):
    period_changed = Signal()

    def __init__(self, preset: DatePreset = DatePreset.THIS_MONTH) -> None:
        super().__init__()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        self.range_label = QLabel()
        self.range_label.setObjectName("hint")
        self.start = DateEdit()
        self.end = DateEdit()
        self.preset = ChoiceBox([(item.value, item) for item in DatePreset])
        self.preset.setMinimumContentsLength(14)
        self.preset.setAccessibleName("Period")
        self.start.setAccessibleName("From date")
        self.end.setAccessibleName("To date")
        self.preset.set_value(preset)
        for widget in (self.range_label, self.start, self.end, self.preset):
            layout.addWidget(widget)

        self.preset.currentIndexChanged.connect(self._on_preset)
        self.start.dateChanged.connect(self._on_start)
        self.end.dateChanged.connect(self._on_end)
        self._sync()

    def period(self) -> DateRange:
        """The chosen dates. Presets are worked out afresh, so "Today" survives midnight."""
        if self.preset.value() is DatePreset.CUSTOM:
            return DateRange(self.start.day(), self.end.day())
        return resolve_preset(self.preset.value())

    def _sync(self) -> None:
        custom = self.preset.value() is DatePreset.CUSTOM
        self.start.setVisible(custom)
        self.end.setVisible(custom)
        self.range_label.setVisible(not custom)
        period = self.period()
        text = format_date(period.start)
        if period.days > 1:
            text += f" – {format_date(period.end)}"
        self.range_label.setText(text)

    def _on_preset(self) -> None:
        if self.preset.value() is DatePreset.CUSTOM:
            # Start from this month instead of whatever was typed last time.
            period = resolve_preset(DatePreset.THIS_MONTH)
            self._set_dates(period)
        self._sync()
        self.period_changed.emit()

    def set_custom(self, period: DateRange) -> None:
        self.preset.blockSignals(True)
        self.preset.set_value(DatePreset.CUSTOM)
        self.preset.blockSignals(False)
        self._set_dates(period)
        self._sync()
        self.period_changed.emit()

    def _set_dates(self, period: DateRange) -> None:
        for edit, day in ((self.start, period.start), (self.end, period.end)):
            edit.blockSignals(True)
            edit.set_day(day)
            edit.blockSignals(False)

    # Moving one end past the other drags it along, so the range is always valid.

    def _on_start(self) -> None:
        if self.start.day() > self.end.day():
            self._set_dates(DateRange(self.start.day(), self.start.day()))
        self.period_changed.emit()

    def _on_end(self) -> None:
        if self.end.day() < self.start.day():
            self._set_dates(DateRange(self.end.day(), self.end.day()))
        self.period_changed.emit()
