"""Importing a file: choose it, say what its columns hold, look at the preview, then save."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
)

from app import labels
from app.core.constants import ImportKind, RowState
from app.core.money_utils import format_inr
from app.schemas.imports import (
    FileLayout,
    ImportPreview,
    ImportRequest,
    ImportResult,
    ImportRow,
    SheetCheck,
    SheetLayout,
)
from app.services.system import SystemServices
from app.ui.components.inputs import ChoiceBox, PlacePicker
from app.ui.components.job_panel import JobPanel
from app.ui.components.record_table import RecordTable, TableColumn
from app.ui.pages.planning_page import action_row, button
from app.ui.pages.tabbed_page import SystemView
from app.ui.styles.tokens import Tokens
from app.workers.import_worker import ImportWorker, InspectWorker, PreviewWorker, SheetWorker

_TABLES = (ImportKind.FINANCE_TABLE, ImportKind.HEALTH_TABLE)
_HEADER_ROWS = 25
_FIELD_COLUMNS = 2
# More rows than this would take long to draw, and nobody reads them one by one.
SHOWN_ROWS = 1_000
_ABOUT = {
    ImportKind.FINANCE_DATASHEET: (
        "One sheet for each month, such as “Jan - 2026”, with Credit, Debit and Description "
        "columns for each account."
    ),
    ImportKind.HEALTH_DATASHEET: (
        "Every sheet with a Date heading beside others such as Weight (kg), Steps and Water (L)."
    ),
    ImportKind.FINANCE_TABLE: (
        "Any list with a date and an amount in each row, such as a bank statement."
    ),
    ImportKind.HEALTH_TABLE: "Any list with one day in each row.",
}
_ROWS: list[TableColumn[ImportRow]] = [
    TableColumn("Description", 170, lambda r: r.description),
    TableColumn("Date", 115, lambda r: labels.format_date(r.day) if r.day else ""),
    TableColumn(
        "Amount",
        110,
        lambda r: "" if r.amount_minor is None else format_inr(r.amount_minor),
        is_amount=True,
    ),
    TableColumn(
        "Result",
        110,
        lambda r: labels.ROW_STATE[r.state],
        tone=lambda r: labels.ROW_TONE.get(r.state),
    ),
    TableColumn("Remark", 300, lambda r: r.message),
    TableColumn("Saved as", 150, lambda r: r.kind_text),
    TableColumn("Account", 190, lambda r: r.place_text),
    TableColumn("Sheet and row", 150, lambda r: f"{r.sheet}, row {r.row}"),
]
_CHECKS: list[TableColumn[SheetCheck]] = [
    TableColumn("Total", 230, lambda c: c.name),
    TableColumn("Sheet", 130, lambda c: c.sheet),
    TableColumn("In the file", 130, lambda c: c.in_file, is_amount=True),
    TableColumn("Rows read", 130, lambda c: c.read, is_amount=True),
    TableColumn(
        "Result",
        100,
        lambda c: "Agrees" if c.agrees else "Differs",
        tone=lambda c: "good" if c.agrees else "bad",
    ),
]


class ImportView(SystemView[SystemServices]):
    def __init__(self, services: SystemServices, tokens: Tokens) -> None:
        super().__init__(services, tokens)
        self._layout: FileLayout | None = None
        self._sheet: SheetLayout | None = None
        self._preview: ImportPreview | None = None
        self.columns: dict[str, ChoiceBox] = {}
        self.job = JobPanel()
        self._build_file()
        self._build_table_options()
        self._build_check()
        self._build_preview()
        self.content.addStretch(1)
        self.job.failed.connect(self.failed)
        self.job.busy_changed.connect(self._on_busy)
        self._show_kind()

    # --- Building ---------------------------------------------------------------------

    def _build_file(self) -> None:
        self.choose_button = button("Choose file", self.choose_file, primary=True)
        section = self._add_section("Import a file", self.choose_button)
        self.file_name = QLabel("No file chosen")
        self.file_name.setObjectName("strong")
        section.addWidget(self.file_name)
        section.addWidget(
            self._hint(
                "Excel (.xlsx) or CSV. You see every row before anything is saved, rows that "
                "are already in the app are skipped, and a backup is made first."
            )
        )
        self.kind = ChoiceBox(labels.options(labels.IMPORT_KIND))
        self.kind_row = QWidget()
        form = QFormLayout(self.kind_row)
        form.setContentsMargins(0, 0, 0, 0)
        form.setHorizontalSpacing(16)
        form.addRow("What it holds", self.kind)
        self.about = self._hint()
        form.addRow("", self.about)
        self.opening = QCheckBox("Set opening balances from the first month, if none are set yet")
        self.opening.setChecked(True)
        form.addRow("", self.opening)
        self._opening_form = form
        section.addWidget(self.kind_row)
        self.kind.currentIndexChanged.connect(self._show_kind)
        self.opening.toggled.connect(self._forget_preview)

    def _build_table_options(self) -> None:
        self.table_card = QFrame()
        self.table_card.setObjectName("card")
        layout = QVBoxLayout(self.table_card)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(10)
        heading = QLabel("Columns")
        heading.setObjectName("sectionTitle")
        layout.addWidget(heading)
        form = QFormLayout()
        form.setHorizontalSpacing(16)
        form.setVerticalSpacing(10)
        self.sheet = ChoiceBox()
        self.header_row = ChoiceBox([(f"Row {n}", n) for n in range(1, _HEADER_ROWS + 1)])
        form.addRow("Sheet", self.sheet)
        form.addRow("Headings are in", self.header_row)
        layout.addLayout(form)
        self.samples = self._hint()
        layout.addWidget(self.samples)
        self.fields = QGridLayout()
        self.fields.setHorizontalSpacing(12)
        self.fields.setVerticalSpacing(8)
        layout.addLayout(self.fields)
        self.day_first = QCheckBox("Dates such as 03/04 are day first (3 April)")
        self.day_first.setChecked(True)
        layout.addWidget(self.day_first)
        self.finance_options = QWidget()
        finance = QFormLayout(self.finance_options)
        finance.setContentsMargins(0, 0, 0, 0)
        finance.setHorizontalSpacing(16)
        self.place = PlacePicker(self._services.imports.accounts())
        finance.addRow("Account, if a row names none", self.place)
        self.positive = QCheckBox("Amounts without a minus sign are money received")
        finance.addRow("", self.positive)
        layout.addWidget(self.finance_options)
        self.content.addWidget(self.table_card)
        self.sheet.currentIndexChanged.connect(self._on_sheet)
        self.header_row.currentIndexChanged.connect(self._on_header_row)
        self.day_first.toggled.connect(self._forget_preview)
        self.positive.toggled.connect(self._forget_preview)
        self.place.changed.connect(self._forget_preview)

    def _build_check(self) -> None:
        self.check_button = button("Check the file", self.check, primary=True)
        self.content.addWidget(self.job)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(self.check_button)
        self.content.addLayout(row)

    def _build_preview(self) -> None:
        self.preview_card = QFrame()
        self.preview_card.setObjectName("card")
        layout = QVBoxLayout(self.preview_card)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(10)
        top = QHBoxLayout()
        heading = QLabel("Preview")
        heading.setObjectName("sectionTitle")
        self.state = ChoiceBox(labels.options(labels.ROW_STATE), any_label="All rows")
        self.state.setMinimumContentsLength(14)
        self.state.setSizePolicy(
            self.state.sizePolicy().Policy.Fixed, self.state.sizePolicy().Policy.Fixed
        )
        self.state.setAccessibleName("Rows to show")
        top.addWidget(heading)
        top.addStretch(1)
        top.addWidget(self.state)
        layout.addLayout(top)
        self.summary = QLabel()
        self.summary.setObjectName("strong")
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        self.remarks = self._hint()
        layout.addWidget(self.remarks)
        self.rows = RecordTable(_ROWS, "No rows of this kind")
        self.rows.tones = self._tokens.tones
        layout.addWidget(self.rows)
        self.problems_button = button("Save problem rows", self.save_problems)
        self.import_button = button("Import", self.import_rows, primary=True)
        self.shown = self._hint()
        layout.addLayout(action_row(self.shown, (self.problems_button, self.import_button)))
        self.checks_title = QLabel("Totals written in the file")
        self.checks_title.setObjectName("sectionTitle")
        self.checks = RecordTable(_CHECKS, "")
        self.checks.tones = self._tokens.tones
        layout.addWidget(self.checks_title)
        layout.addWidget(self.checks)
        self.content.addWidget(self.preview_card)
        self.state.currentIndexChanged.connect(self._show_rows)

    def set_theme(self, tokens: Tokens) -> None:
        super().set_theme(tokens)
        self.rows.tones = self.checks.tones = tokens.tones
        self._show_rows()
        if self._preview is not None:
            self.checks.set_records(self._preview.checks, key=id)

    def refresh(self) -> None:
        """Nothing here changes by itself."""

    # --- The file ---------------------------------------------------------------------

    def choose_file(self) -> None:
        chosen, _filter = QFileDialog.getOpenFileName(
            self, "Import a file", "", "Spreadsheets (*.xlsx *.xlsm *.csv *.tsv *.txt)"
        )
        if chosen:
            self.open_file(Path(chosen))

    def open_file(self, path: Path) -> None:
        self._forget_preview()
        self._layout = None
        self._show_kind()
        self.job.run(InspectWorker(self._services.imports, path), self._on_inspected)

    def _on_inspected(self, layout: FileLayout) -> None:
        self._layout = layout
        self.file_name.setText(layout.path.name)
        self.sheet.blockSignals(True)
        self.sheet.set_options([(sheet.name, sheet.name) for sheet in layout.sheets])
        self.sheet.setCurrentIndex(0)
        self.sheet.blockSignals(False)
        self.kind.blockSignals(True)
        self.kind.set_value(layout.suggested)
        self.kind.blockSignals(False)
        self._set_sheet(layout.sheets[0])

    def _show_kind(self) -> None:
        kind: ImportKind = self.kind.value()
        has_file = self._layout is not None
        self.kind_row.setVisible(has_file)
        self.about.setText(_ABOUT[kind])
        self._opening_form.setRowVisible(self.opening, kind is ImportKind.FINANCE_DATASHEET)
        self.table_card.setVisible(has_file and kind in _TABLES)
        self.finance_options.setVisible(kind is ImportKind.FINANCE_TABLE)
        self.check_button.setVisible(has_file)
        self._forget_preview()
        if has_file and kind in _TABLES:
            self._show_fields()

    def _set_sheet(self, sheet: SheetLayout) -> None:
        self._sheet = sheet
        self.header_row.blockSignals(True)
        self.header_row.set_value(sheet.header_row)
        self.header_row.blockSignals(False)
        self._show_kind()

    def _on_sheet(self) -> None:
        if self._layout is not None:
            self._set_sheet(next(s for s in self._layout.sheets if s.name == self.sheet.value()))

    def _on_header_row(self) -> None:
        if self._layout is not None:
            self._forget_preview()
            self.job.run(
                SheetWorker(
                    self._services.imports,
                    self._layout.path,
                    self.sheet.value(),
                    self.header_row.value(),
                ),
                self._set_sheet,
            )

    def _show_fields(self) -> None:
        """One drop-down of the file's columns for each thing that can be imported."""
        while (item := self.fields.takeAt(0)) is not None:
            if item.widget() is not None:
                item.widget().deleteLater()
        self.columns = {}
        sheet = self._sheet
        if sheet is None:
            return
        imports, kind = self._services.imports, self.kind.value()
        found = imports.suggest_mapping(kind, sheet.headers)
        choices = [
            (header or f"Column {index + 1}", index) for index, header in enumerate(sheet.headers)
        ]
        for number, field in enumerate(imports.fields(kind)):
            box = ChoiceBox(choices, any_label="Not in the file")
            box.set_value(found.get(field.key))
            box.setAccessibleName(field.label)
            box.currentIndexChanged.connect(self._forget_preview)
            self.columns[field.key] = box
            name = QLabel(f"{field.label} (required)" if field.is_required else field.label)
            row, side = divmod(number, _FIELD_COLUMNS)
            self.fields.addWidget(name, row, side * 2)
            self.fields.addWidget(box, row, side * 2 + 1)
            self.fields.setColumnStretch(side * 2 + 1, 1)
        first = next(iter(sheet.samples), ())
        text = labels.count(sheet.row_count, "row")
        if first:
            text += ". The first one is: " + " | ".join(value for value in first if value)
        self.samples.setText(text)

    # --- The preview ------------------------------------------------------------------

    def request(self) -> ImportRequest:
        assert self._layout is not None
        kind: ImportKind = self.kind.value()
        if kind not in _TABLES:
            return ImportRequest(
                path=self._layout.path,
                kind=kind,
                set_opening_balances=self.opening.isChecked(),
            )
        return ImportRequest(
            path=self._layout.path,
            kind=kind,
            sheet=self.sheet.value(),
            header_row=self.header_row.value(),
            mapping={
                key: box.value() for key, box in self.columns.items() if box.value() is not None
            },
            account_id=self.place.account_id,
            envelope_id=self.place.envelope_id,
            day_first=self.day_first.isChecked(),
            positive_is_income=self.positive.isChecked(),
        )

    def check(self) -> None:
        if self._layout is None:
            return
        self._forget_preview()
        self.job.run(PreviewWorker(self._services.imports, self.request()), self._on_checked)

    def _on_checked(self, preview: ImportPreview) -> None:
        self._preview = preview
        new, wrong = preview.count(RowState.NEW), preview.count(RowState.ERROR)
        self.summary.setText(
            f"{new} new, {preview.count(RowState.DUPLICATE)} already saved, "
            f"{labels.count(wrong, 'problem')}, {preview.count(RowState.IGNORED)} left out"
        )
        remarks = list(preview.remarks)
        if preview.opening_balances and preview.opening_date:
            remarks.append(
                f"Opening balances will be set for {labels.format_date(preview.opening_date)}"
            )
        self.remarks.setText("\n".join(remarks))
        self.remarks.setVisible(bool(remarks))
        self.import_button.setText(f"Import {labels.count(new, 'row')}")
        self.import_button.setEnabled(new > 0)
        self.problems_button.setEnabled(wrong > 0)
        differing = sorted(preview.checks, key=lambda check: check.agrees)
        self.checks.set_records(differing, key=id)
        self.checks_title.setVisible(bool(differing))
        self.checks.setVisible(bool(differing))
        self.state.blockSignals(True)
        self.state.set_value(RowState.ERROR if wrong else None)
        self.state.blockSignals(False)
        self._show_rows()
        self.preview_card.show()

    def _show_rows(self) -> None:
        if self._preview is None:
            return
        wanted: RowState | None = self.state.value()
        rows = [row for row in self._preview.rows if wanted is None or row.state is wanted]
        self.rows.set_records(rows[:SHOWN_ROWS], key=lambda row: (row.sheet, row.row, id(row)))
        self.shown.setText(
            f"The first {SHOWN_ROWS:,} of {len(rows):,} rows are shown"
            if len(rows) > SHOWN_ROWS
            else ""
        )

    def _forget_preview(self) -> None:
        """A preview counts only for the choices it was made with."""
        self._preview = None
        self.rows.set_records([], key=id)
        self.preview_card.hide()

    def save_problems(self) -> None:
        preview = self._preview
        if preview is None:
            return
        suggested = preview.request.path.with_name(f"{preview.request.path.stem}_problems.csv")
        chosen, _filter = QFileDialog.getSaveFileName(
            self, "Save problem rows", str(suggested), "CSV (*.csv)"
        )
        if chosen:
            path = Path(chosen)
            self._run(
                lambda: self._services.imports.save_problems(preview, path), f"Saved {path.name}"
            )

    def import_rows(self) -> None:
        if self._preview is not None:
            self.job.run(
                ImportWorker(self._services.imports, self._services.backups, self._preview),
                self._on_imported,
                wait_title="Importing",
            )

    def _on_imported(self, result: ImportResult) -> None:
        text = f"Imported {labels.count(result.added, 'row')}"
        if result.left_out:
            text += f". {labels.count(result.left_out, 'problem row')} not imported"
        self._layout = None
        self.file_name.setText("No file chosen")
        self._show_kind()
        self.changed.emit(text, False)

    def _on_busy(self, busy: bool) -> None:
        for part in (self.choose_button, self.kind_row, self.table_card, self.check_button):
            part.setDisabled(busy)
