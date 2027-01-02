"""The Reports section: saving reports, and importing files."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import QCheckBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel

from app import labels
from app.core.constants import ExportStatus, ReportKind
from app.core.date_utils import DateRange
from app.schemas.reports import ExportRecord, ExportResult, ReportOptions
from app.services.system import SystemServices
from app.services.system.settings_service import local_time
from app.ui.components.date_filter import DateFilter
from app.ui.components.files import open_path
from app.ui.components.inputs import ChoiceBox
from app.ui.components.job_panel import JobPanel
from app.ui.components.record_table import RecordTable, TableColumn
from app.ui.pages.import_view import ImportView
from app.ui.pages.planning_page import action_row, button
from app.ui.pages.tabbed_page import SystemView, TabbedPage
from app.ui.styles.tokens import Tokens
from app.ui.theme_manager import ThemeManager
from app.workers.report_worker import ReportWorker

_SENSITIVE = {
    ReportKind.FINANCE: "Leave out payees, accounts, payment methods and balances",
    ReportKind.HEALTH: "Leave out weight, calories, mood and stress",
}
_COLUMNS: list[TableColumn[ExportRecord]] = [
    TableColumn("File", 250, lambda r: Path(r.file_path).name),
    TableColumn("Period", 210, lambda r: _period(r)),
    TableColumn("Made", 150, lambda r: labels.format_moment(local_time(r.created_at))),
    TableColumn("Size", 80, lambda r: labels.format_size(r.file_size_bytes), is_amount=True),
    TableColumn(
        "Result",
        90,
        lambda r: labels.EXPORT_STATUS[r.status],
        tone=lambda r: "good" if r.status is ExportStatus.SUCCESS else "bad",
    ),
]


def _period(record: ExportRecord) -> str:
    if record.period_start is None or record.period_end is None:
        return ""
    start = labels.format_date(record.period_start)
    if record.period_start == record.period_end:
        return start
    return f"{start} – {labels.format_date(record.period_end)}"


class ExportView(SystemView[SystemServices]):
    def __init__(self, services: SystemServices, tokens: Tokens) -> None:
        super().__init__(services, tokens)
        self.kind = ChoiceBox(labels.options(labels.REPORT_KIND))
        self.format = ChoiceBox(labels.options(labels.EXPORT_FORMAT))
        self.date_filter = DateFilter()
        self.notes = QCheckBox("Include notes")
        self.notes.setChecked(True)
        self.sensitive = QCheckBox()
        self.folder = self._hint()
        self.save_button = button("Save report", self.export, primary=True)
        self.job = JobPanel()

        section = self._add_section("Save a report")
        form = QFormLayout()
        form.setHorizontalSpacing(16)
        form.setVerticalSpacing(10)
        form.addRow("Report", self.kind)
        form.addRow("Format", self.format)
        period = QHBoxLayout()
        period.addWidget(self.date_filter)
        period.addStretch(1)
        form.addRow("Period", period)
        form.addRow("", self.notes)
        form.addRow("", self.sensitive)
        folder = QHBoxLayout()
        folder.addWidget(self.folder, stretch=1)
        folder.addWidget(button("Change folder", self.choose_folder))
        form.addRow("Save in", folder)
        section.addLayout(form)
        section.addWidget(
            self._hint(
                "The totals are added up again from the rows and compared with the dashboard "
                "before a report is saved. Files are not encrypted."
            )
        )
        section.addWidget(self.job)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(self.save_button)
        section.addLayout(row)

        history = self._add_section("Earlier reports")
        self.history = RecordTable(_COLUMNS, "Reports you save are listed here")
        self.history.tones = tokens.tones
        self.reason = QLabel()
        self.reason.setObjectName("hint")
        self.reason.setWordWrap(True)
        self.open_button = button("Open file", lambda: self._open_selected(folder=False))
        self.show_button = button("Open folder", lambda: self._open_selected(folder=True))
        history.addWidget(self.history)
        history.addLayout(action_row(self.reason, (self.show_button, self.open_button)))
        self.content.addStretch(1)

        self.kind.currentIndexChanged.connect(self._show_kind)
        self.history.selection_changed.connect(self._show_selection)
        self.history.activated_row.connect(lambda: self._open_selected(folder=False))
        self.job.failed.connect(self.failed)
        self.job.busy_changed.connect(self.save_button.setDisabled)
        self._show_kind()
        self._show_selection()

    def set_theme(self, tokens: Tokens) -> None:
        super().set_theme(tokens)
        self.history.tones = tokens.tones

    @property
    def save_folder(self) -> Path:
        chosen = self._services.settings.preferences().export_folder
        return Path(chosen) if chosen else self._services.config.exports_dir

    def refresh(self) -> None:
        self.folder.setText(str(self.save_folder))
        self.history.set_records(self._services.reports.history(), key=lambda record: record.id)

    def choose_folder(self) -> None:
        chosen = QFileDialog.getExistingDirectory(self, "Save reports in", str(self.save_folder))
        if chosen:
            self._run(
                lambda: self._services.settings.update(export_folder=chosen),
                "Reports will be saved there from now on",
            )

    def options(self) -> ReportOptions:
        period: DateRange = self.date_filter.period()
        return ReportOptions(
            kind=self.kind.value(),
            period=period,
            include_notes=self.notes.isChecked(),
            hide_sensitive=self.sensitive.isChecked(),
        )

    def export(self) -> None:
        self.job.run(
            ReportWorker(
                self._services.reports, self.options(), self.format.value(), self.save_folder
            ),
            self._on_saved,
        )

    def _on_saved(self, result: ExportResult) -> None:
        self.changed.emit(f"Saved {result.path.name}", False)

    def _show_kind(self) -> None:
        self.sensitive.setText(_SENSITIVE[self.kind.value()])

    def _show_selection(self) -> None:
        record = self.history.current()
        saved = record is not None and record.status is ExportStatus.SUCCESS
        self.open_button.setEnabled(saved)
        self.show_button.setEnabled(saved)
        text = ""
        if record is not None:
            text = record.file_path if saved else record.error_message or ""
        self.reason.setText(text)

    def _open_selected(self, *, folder: bool) -> None:
        record = self.history.current()
        if record is None or record.status is not ExportStatus.SUCCESS:
            return
        path = Path(record.file_path)
        self._attempt(lambda: open_path(path.parent if folder else path))


class ReportsPage(TabbedPage):
    def __init__(self, title: str, services: SystemServices, theme_manager: ThemeManager) -> None:
        tokens = theme_manager.theme.tokens
        self.exports = ExportView(services, tokens)
        self.imports = ImportView(services, tokens)
        super().__init__(title, {"Export": self.exports, "Import": self.imports}, theme_manager)
