"""The daily log: what was recorded on each day, with a column for each active metric."""

from __future__ import annotations

from datetime import date

from PySide6.QtWidgets import QAbstractItemView, QHBoxLayout, QVBoxLayout

from app.core.constants import MetricDataType, MetricKey
from app.core.date_utils import DateRange
from app.schemas.health import HealthEntryRead, MetricRead
from app.services.health import HealthServices
from app.ui.components.record_table import RecordTable, TableColumn
from app.ui.dialogs.add_health_entry import AddHealthEntryDialog
from app.ui.labels import count, format_date, metric_title, metric_value
from app.ui.pages.planning_page import PlanningPage, button
from app.ui.styles.tokens import Tokens

MAX_MISSING_SHOWN = 5


def _column(metric: MetricRead) -> TableColumn[HealthEntryRead]:
    title = metric_title(metric)

    def text(entry: HealthEntryRead) -> str:
        shown = metric_value(metric, entry.values.get(metric.metric_key))
        # A typed figure need not agree with the two times beside it.
        if metric.metric_key == MetricKey.SLEEP and shown and entry.sleep_is_manual:
            shown += " (typed)"
        return shown

    wide = metric.data_type in (MetricDataType.CATEGORY, MetricDataType.TEXT)
    width = max(150 if wide else 90, len(title) * 8 + 28)
    return TableColumn(title, width, text, is_amount=metric.is_numeric)


class HealthEntryPage(PlanningPage[HealthServices]):
    def __init__(self, services: HealthServices, tokens: Tokens) -> None:
        super().__init__(services, tokens)
        self.add_button = button("Log a day", self.add_entry)
        self.edit_button = button("Edit", self.edit_entry)
        self.delete_button = button("Delete", self.delete_entry)
        section = self._add_section("Daily log", self.add_button)
        self.note = self._hint()
        section.addWidget(self.note)
        self._holder = QVBoxLayout()
        section.addLayout(self._holder)
        actions = QHBoxLayout()
        self.fill_button = button("Fill in a missing day", self.fill_missing)
        actions.addWidget(self.fill_button)
        actions.addStretch(1)
        actions.addWidget(self.edit_button)
        actions.addWidget(self.delete_button)
        section.addLayout(actions)
        self.content.addStretch(1)
        self._missing: tuple[date, ...] = ()
        self._metrics: list[MetricRead] | None = None
        self._show_columns(services.metrics.metrics(active_only=True))

    def _show_columns(self, metrics: list[MetricRead]) -> None:
        """Build the table again when the metrics in use have changed."""
        metrics = [metric.model_copy(update={"days_logged": 0}) for metric in metrics]
        if metrics == self._metrics:
            return
        if self._metrics is not None:
            self._holder.removeWidget(self.table)
            self.table.hide()
            self.table.deleteLater()
        self._metrics = metrics
        self.table: RecordTable[HealthEntryRead] = RecordTable(
            [
                TableColumn("Date", 120, lambda e: format_date(e.entry_date)),
                *(_column(metric) for metric in metrics),
                TableColumn("Notes", 240, lambda e: (e.notes or "").replace("\n", " ")),
            ],
            "Nothing logged in this period. Press Ctrl+H to log a day.",
            max_rows=16,
        )
        self.table.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.table.selection_changed.connect(self._show_actions)
        self.table.activated_row.connect(self.edit_entry)
        self._holder.addWidget(self.table)
        self._show_actions()

    def refresh(self, period: DateRange) -> None:
        self._show_columns(self._services.metrics.metrics(active_only=True))
        entries = self._services.entries.entries(period)
        self.table.set_records(entries, lambda entry: entry.id)
        self._missing = self._services.analytics.summary(period).missing_days
        text = f"{count(len(entries), 'day')} logged."
        if self._missing:
            latest = [format_date(day) for day in self._missing[: -MAX_MISSING_SHOWN - 1 : -1]]
            more = len(self._missing) - len(latest)
            text += f" {count(len(self._missing), 'day')} missing: {', '.join(latest)}"
            text += f" and {more} earlier." if more else "."
        self.note.setText(text)
        self.fill_button.setVisible(bool(self._missing))

    def _show_actions(self) -> None:
        chosen = self.table.current() is not None
        self.edit_button.setEnabled(chosen)
        self.delete_button.setEnabled(chosen)

    def add_entry(self, day: date | None = None) -> AddHealthEntryDialog:
        return self._open(AddHealthEntryDialog(self._services, day=day, parent=self))

    def fill_missing(self) -> AddHealthEntryDialog | None:
        """Open the latest missing day, which is the easiest to remember."""
        return self.add_entry(self._missing[-1]) if self._missing else None

    def edit_entry(self) -> AddHealthEntryDialog | None:
        entry = self.table.current()
        if entry is None:
            return None
        return self._open(AddHealthEntryDialog(self._services, entry, parent=self))

    def delete_entry(self) -> None:
        entry = self.table.current()
        if entry is not None:
            self._delete(self._services.entries.delete, entry.id, format_date(entry.entry_date))
