"""Log a day's health. The fields follow the metrics that are switched on."""

from __future__ import annotations

from collections import defaultdict
from datetime import date
from typing import Any

from PySide6.QtCore import QDate, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtWidgets import (
    QFormLayout,
    QGridLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from app.core.constants import MetricDataType, MetricKey
from app.core.date_utils import parse_time
from app.core.exceptions import ValidationError
from app.schemas.common import validated
from app.schemas.health import HealthEntryInput, HealthEntryRead, MetricRead
from app.services.health import HealthServices
from app.services.health.entry_service import sleep_hours
from app.ui.components.inputs import ChoiceBox, DateEdit
from app.ui.dialogs.form_dialog import FormDialog
from app.ui.dialogs.metric_dialog import plain_number, read_number
from app.ui.labels import format_date, format_number, metric_title

NOT_LOGGED = "Not logged"


class _StillChoiceBox(ChoiceBox):
    """Scrolling the form must not change an answer on the way past."""

    def wheelEvent(self, event: QWheelEvent) -> None:
        event.ignore()


class MetricField:
    """The control for one metric, with nothing logged as its blank state."""

    def __init__(self, metric: MetricRead) -> None:
        self.metric = metric
        self.edit: QLineEdit | ChoiceBox
        kind = metric.data_type
        if kind is MetricDataType.RATING:
            steps = range(int(metric.min_value or 1), int(metric.max_value or 5) + 1)
            self.edit = _StillChoiceBox([(str(n), n) for n in steps], any_label=NOT_LOGGED)
        elif kind is MetricDataType.CATEGORY:
            self.edit = _StillChoiceBox([(o, o) for o in metric.options], any_label=NOT_LOGGED)
        elif kind is MetricDataType.BOOLEAN:
            self.edit = _StillChoiceBox([("Yes", True), ("No", False)], any_label=NOT_LOGGED)
        else:
            self.edit = QLineEdit()
            self.edit.setPlaceholderText(NOT_LOGGED)
        self.edit.setAccessibleName(metric.display_name)

    def value(self) -> Any:
        if isinstance(self.edit, ChoiceBox):
            return self.edit.value()
        if self.metric.data_type is MetricDataType.TEXT:
            return self.edit.text().strip() or None
        return read_number(self.edit, self.metric.display_name)

    def set_value(self, value: Any) -> None:
        if isinstance(self.edit, ChoiceBox):
            self.edit.set_value(value)
        else:
            self.edit.setText(value if isinstance(value, str) else plain_number(value))

    def state(self) -> object:
        return self.edit.value() if isinstance(self.edit, ChoiceBox) else self.edit.text()


class AddHealthEntryDialog(FormDialog):
    """Logs a day, opening what is already there.

    With ``entry`` it edits that entry, and the date moves it to another day. Otherwise the
    date picks the day to fill in.
    """

    def __init__(
        self,
        services: HealthServices,
        entry: HealthEntryRead | None = None,
        day: date | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__("Log health", parent)
        self._services = services
        self._picks_day = entry is None
        self._entry: HealthEntryRead | None = None
        today = date.today()
        self.date = DateEdit(entry.entry_date if entry else day or today)
        self.date.setMaximumDate(QDate(today.year, today.month, today.day))
        # Otherwise typing "12" would first open the 1st.
        self.date.setKeyboardTracking(False)
        self.form.addRow("Date", self.date)

        self.sleep_start, self.wake_time = QLineEdit(), QLineEdit()
        self.sleep_start.setPlaceholderText("22:30")
        self.wake_time.setPlaceholderText("06:15")
        self.sleep_hint = QLabel()
        self.sleep_hint.setObjectName("hint")
        self.notes = QPlainTextEdit()
        self.notes.setFixedHeight(56)
        self.notes.setTabChangesFocus(True)
        self.notes.setAccessibleName("Notes")
        self.fields = {
            metric.metric_key: MetricField(metric)
            for metric in services.metrics.metrics(active_only=True)
        }
        layout = self.layout()
        assert isinstance(layout, QVBoxLayout)
        layout.insertWidget(1, self._build_fields(), stretch=1)
        self.resize(760, 650)

        for edit in (self.sleep_start, self.wake_time):
            edit.textChanged.connect(self._show_sleep)
        if MetricKey.SLEEP in self.fields:
            hours = self.fields[MetricKey.SLEEP].edit
            assert isinstance(hours, QLineEdit)
            hours.setPlaceholderText("From the times")
            hours.textChanged.connect(self._show_sleep)
        self._load(entry or services.entries.on(self.date.day()))
        self.date.dateChanged.connect(self._on_date)

    def _build_fields(self) -> QScrollArea:
        """Two columns of groups, each new group going to the shorter one."""
        groups: dict[str, list[MetricField]] = defaultdict(list)
        for field in self.fields.values():
            groups[field.metric.category].append(field)
        content = QWidget()
        content.setObjectName("scrollContent")
        grid = QGridLayout(content)
        grid.setContentsMargins(0, 0, 8, 0)
        grid.setHorizontalSpacing(32)
        columns = [QVBoxLayout(), QVBoxLayout()]
        heights = [0, 0]
        for index, column in enumerate(columns):
            column.setSpacing(10)
            grid.addLayout(column, 0, index)
            grid.setColumnStretch(index, 1)
        for name, fields in groups.items():
            shorter = heights.index(min(heights))
            heading = QLabel(name)
            heading.setObjectName("sectionTitle")
            form = QFormLayout()
            form.setHorizontalSpacing(16)
            form.setVerticalSpacing(8)
            form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
            for field in fields:
                is_sleep = field.metric.metric_key == MetricKey.SLEEP
                if is_sleep:
                    form.addRow("Fell asleep at", self.sleep_start)
                    form.addRow("Woke up at", self.wake_time)
                    heights[shorter] += 3
                form.addRow(metric_title(field.metric), field.edit)
                if is_sleep:
                    form.addRow("", self.sleep_hint)
            heights[shorter] += len(fields) + 1
            columns[shorter].addWidget(heading)
            columns[shorter].addLayout(form)
        for column in columns:
            column.addStretch(1)
        notes_title = QLabel("Notes")
        notes_title.setObjectName("sectionTitle")
        grid.addWidget(notes_title, 1, 0, 1, 2)
        grid.addWidget(self.notes, 2, 0, 1, 2)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.viewport().setAutoFillBackground(False)
        scroll.setWidget(content)
        return scroll

    # --- Filling in -------------------------------------------------------------------

    def _load(self, entry: HealthEntryRead | None) -> None:
        self._entry = entry
        values = entry.values if entry else {}
        for key, field in self.fields.items():
            from_times = key == MetricKey.SLEEP and entry and not entry.sleep_is_manual
            field.set_value(None if from_times else values.get(key))
        for edit, moment in (
            (self.sleep_start, entry and entry.sleep_start),
            (self.wake_time, entry and entry.wake_time),
        ):
            edit.setText(f"{moment:%H:%M}" if moment else "")
        self.notes.setPlainText(entry.notes or "" if entry else "")
        self.setWindowTitle(
            f"Edit health entry for {format_date(entry.entry_date)}" if entry else "Log health"
        )
        self._loaded_day = self.date.day()
        self._loaded = self._state()
        self._show_sleep()

    def _state(self) -> tuple[object, ...]:
        return (
            self.sleep_start.text(),
            self.wake_time.text(),
            self.notes.toPlainText(),
            *(field.state() for field in self.fields.values()),
        )

    def _on_date(self) -> None:
        self.error.hide()
        if not self._picks_day:
            return
        day = self.date.day()
        found = self._services.entries.on(day)
        if self._state() == self._loaded:
            self._load(found)
        elif self._entry is not None or found is not None:
            # Keep what was typed on its own day instead of mixing two days.
            self.date.blockSignals(True)
            self.date.set_day(self._loaded_day)
            self.date.blockSignals(False)
            reason = (
                f"{format_date(day)} already has an entry"
                if self._entry is None
                else f"You have unsaved changes for {format_date(self._loaded_day)}"
            )
            self._show_error(f"{reason}. Save or cancel this one first.")
        else:
            self._loaded_day = day

    def _show_sleep(self) -> None:
        typed = self.fields.get(MetricKey.SLEEP)
        try:
            hours = sleep_hours(
                parse_time(self.sleep_start.text()), parse_time(self.wake_time.text())
            )
        except ValidationError:
            hours = None
        if typed is not None and typed.state():
            self.sleep_hint.setText("The hours you typed are used")
        elif hours is not None:
            self.sleep_hint.setText(f"{format_number(hours)} hrs from these times")
        else:
            self.sleep_hint.setText("Enter both times, or just the hours")

    def _show_error(self, text: str) -> None:
        self.error.setText(text)
        self.error.show()

    # --- Saving -----------------------------------------------------------------------

    def _submit(self) -> tuple[str, bool]:
        data = validated(
            HealthEntryInput,
            entry_date=self.date.day(),
            sleep_start=parse_time(self.sleep_start.text()),
            wake_time=parse_time(self.wake_time.text()),
            values={key: field.value() for key, field in self.fields.items()},
            notes=self.notes.toPlainText(),
        )
        entries = self._services.entries
        if self._entry is None:
            entries.create(data)
            return f"Logged {format_date(data.entry_date)}", False
        entries.update(self._entry.id, data)
        return f"Updated {format_date(data.entry_date)}", False
