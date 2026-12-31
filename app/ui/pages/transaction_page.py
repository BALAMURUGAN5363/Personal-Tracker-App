"""Find, edit, classify and delete transactions."""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from app.core.constants import CATEGORY_TYPE_FOR, CategoryType
from app.core.date_utils import DateRange
from app.core.exceptions import ConfirmationRequiredError, PersonalPulseError
from app.core.money_utils import format_inr
from app.schemas.common import validated
from app.schemas.finance import BulkEdit, TransactionFilter
from app.services.finance import FinanceServices
from app.ui import labels
from app.ui.components.confirmation_dialog import confirm
from app.ui.components.data_table import TransactionTable, TransactionTableModel
from app.ui.components.inputs import AmountEdit, ChoiceBox, PlacePicker

TYPING_PAUSE_MS = 250


class TransactionPage(QWidget):
    edit_requested = Signal(int)
    changed = Signal(str)

    def __init__(self, services: FinanceServices, period: DateRange) -> None:
        super().__init__()
        self._services = services
        self._period = period
        self._categories = services.transactions.categories()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        layout.addLayout(self._build_filters())
        self.error = QLabel()
        self.error.setObjectName("errorText")
        self.error.hide()
        layout.addWidget(self.error)

        self.model = TransactionTableModel(services.transactions)
        self.table = TransactionTable(self.model)
        self.empty = QLabel(self.table)
        self.empty.setObjectName("hint")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        overlay = QVBoxLayout(self.table)
        overlay.addWidget(self.empty)
        layout.addWidget(self.table, stretch=1)
        layout.addWidget(self._build_bulk_bar())
        self.totals = QLabel()
        self.totals.setObjectName("hint")
        layout.addWidget(self.totals)

        self.table.selectionModel().selectionChanged.connect(self._on_selection)
        self.table.doubleClicked.connect(lambda _index: self.edit_selected())
        self.model.rowsInserted.connect(self._show_totals)
        for key, action in (
            ("Return", self.edit_selected),
            ("Enter", self.edit_selected),
            ("Delete", self.delete_selected),
        ):
            QShortcut(
                QKeySequence(key), self.table, action, context=Qt.ShortcutContext.WidgetShortcut
            )
        self._on_selection()

    # --- Filters ----------------------------------------------------------------------

    def _build_filters(self) -> QGridLayout:
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search description or merchant (Ctrl+F)")
        self.search.setClearButtonEnabled(True)
        self.type = ChoiceBox(labels.options(labels.TRANSACTION_TYPE), any_label="All types")
        self.category = ChoiceBox(self._category_options(), any_label="All categories")
        self.place = PlacePicker(self._services.transactions.accounts(), any_label="All accounts")
        self.necessity = ChoiceBox(labels.options(labels.NECESSITY), any_label="Any necessity")
        self.justification = ChoiceBox(
            labels.options(labels.JUSTIFICATION), any_label="Any justification"
        )
        self.payment_method = ChoiceBox(
            labels.options(labels.PAYMENT_METHOD), any_label="Any payment method"
        )
        self.recurring = ChoiceBox(
            [("Repeating", True), ("One-off", False)], any_label="Repeating or not"
        )
        self.minimum = AmountEdit("Minimum ₹")
        self.maximum = AmountEdit("Maximum ₹")
        self.clear_button = QPushButton("Clear filters")
        self.clear_button.clicked.connect(self.clear_filters)

        self._pause = QTimer(self)
        self._pause.setSingleShot(True)
        self._pause.setInterval(TYPING_PAUSE_MS)
        self._pause.timeout.connect(self.reload)
        for edit in (self.search, self.minimum, self.maximum):
            edit.textChanged.connect(lambda _text: self._pause.start())
        self._choices = (
            self.type,
            self.category,
            self.necessity,
            self.justification,
            self.payment_method,
            self.recurring,
        )
        for choice in self._choices:
            choice.currentIndexChanged.connect(lambda _index: self.reload())
        self.place.changed.connect(self.reload)

        grid = QGridLayout()
        grid.setSpacing(8)
        rows: list[list[tuple[QWidget, int]]] = [
            [(self.search, 5), (self.place, 5), (self.clear_button, 2)],
            [
                (self.type, 3),
                (self.category, 3),
                (self.necessity, 3),
                (self.justification, 3),
            ],
            [
                (self.payment_method, 3),
                (self.recurring, 3),
                (self.minimum, 3),
                (self.maximum, 3),
            ],
        ]
        for row, widgets in enumerate(rows):
            column = 0
            for widget, span in widgets:
                grid.addWidget(widget, row, column, 1, span)
                column += span
        for column in range(12):
            grid.setColumnStretch(column, 1)
        return grid

    def _category_options(self) -> list[tuple[str, int]]:
        """Names used by two kinds of category, such as Allowance, say which kind they are."""
        names = [c.name for c in self._categories]
        kinds = {
            CategoryType.INCOME: "income",
            CategoryType.EXPENSE: "expense",
            CategoryType.TRANSFER: "transfer",
            CategoryType.REFUND: "received",
        }
        return [
            (f"{c.name} ({kinds[c.category_type]})" if names.count(c.name) > 1 else c.name, c.id)
            for c in self._categories
        ]

    def filters(self) -> TransactionFilter:
        return validated(
            TransactionFilter,
            text=self.search.text(),
            date_from=self._period.start,
            date_to=self._period.end,
            transaction_type=self.type.value(),
            category_id=self.category.value(),
            account_id=self.place.account_id,
            envelope_id=self.place.envelope_id,
            necessity=self.necessity.value(),
            justification=self.justification.value(),
            payment_method=self.payment_method.value(),
            is_recurring=self.recurring.value(),
            min_amount_minor=self.minimum.minor(),
            max_amount_minor=self.maximum.minor(),
        )

    def clear_filters(self) -> None:
        widgets = (*self._choices, self.place, self.search, self.minimum, self.maximum)
        for widget in widgets:
            widget.blockSignals(True)
        for choice in self._choices:
            choice.set_value(None)
        self.place.set_place(None)
        for edit in (self.search, self.minimum, self.maximum):
            edit.clear()
        for widget in widgets:
            widget.blockSignals(False)
        self.reload()

    def focus_search(self) -> None:
        self.search.setFocus(Qt.FocusReason.ShortcutFocusReason)
        self.search.selectAll()

    # --- Loading ----------------------------------------------------------------------

    def refresh(self, period: DateRange) -> None:
        self._period = period
        self.reload()

    def reload(self) -> None:
        self._pause.stop()
        self.error.hide()
        try:
            self.model.load(self.filters())
        except PersonalPulseError as exc:
            self.error.setText(str(exc))
            self.error.show()
            return
        self.empty.setText("No transactions match. Try another period or clear the filters.")
        self.empty.setVisible(self.model.total_count == 0)
        self._show_totals()
        self._on_selection()

    def _show_totals(self) -> None:
        page = self.model.page
        if page is None:
            return
        shown, total = self.model.rowCount(), page.total_count
        count = f"{total} transaction{'s' if total != 1 else ''}"
        if shown < total:
            count = f"Showing {shown} of {count}"
        self.totals.setText(
            f"{count}     Inflow {format_inr(page.inflow_minor)}     "
            f"Outflow {format_inr(page.outflow_minor)}     "
            f"Transfers {format_inr(page.transfer_minor)}"
        )

    # --- Selection --------------------------------------------------------------------

    def _build_bulk_bar(self) -> QFrame:
        self.bulk_bar = QFrame()
        self.bulk_bar.setObjectName("card")
        layout = QHBoxLayout(self.bulk_bar)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(8)
        self.selection_label = QLabel()
        self.bulk_category = ChoiceBox(any_label="Category…")
        self.bulk_necessity = ChoiceBox(labels.options(labels.NECESSITY), any_label="Necessity…")
        self.bulk_justification = ChoiceBox(
            labels.options(labels.JUSTIFICATION), any_label="Justification…"
        )
        self.apply_button = QPushButton("Apply")
        self.apply_button.clicked.connect(self.apply_bulk_edit)
        self.edit_button = QPushButton("Edit")
        self.edit_button.clicked.connect(self.edit_selected)
        self.delete_button = QPushButton("Delete")
        self.delete_button.clicked.connect(self.delete_selected)
        layout.addWidget(self.selection_label)
        layout.addStretch(1)
        for widget in (
            self.bulk_category,
            self.bulk_necessity,
            self.bulk_justification,
            self.apply_button,
            self.edit_button,
            self.delete_button,
        ):
            layout.addWidget(widget)
        return self.bulk_bar

    def _on_selection(self) -> None:
        rows = self.table.selected()
        self.bulk_bar.setVisible(bool(rows))
        self.selection_label.setText(f"{len(rows)} selected")
        self.edit_button.setEnabled(len(rows) == 1)
        # Only categories that fit every selected entry can be offered.
        kinds = {CATEGORY_TYPE_FOR[row.transaction_type] for row in rows}
        kind = kinds.pop() if len(kinds) == 1 else None
        self.bulk_category.set_options(
            [(c.name, c.id) for c in self._categories if c.category_type is kind]
        )
        self.bulk_category.setEnabled(kind is not None)
        spending = bool(rows) and all(row.is_spending for row in rows)
        for choice in (self.bulk_necessity, self.bulk_justification):
            choice.setEnabled(spending)
            if not spending:
                choice.set_value(None)

    def _selected_ids(self) -> list[int]:
        return [row.id for row in self.table.selected()]

    def apply_bulk_edit(self) -> None:
        try:
            edit = validated(
                BulkEdit,
                category_id=self.bulk_category.value(),
                necessity=self.bulk_necessity.value(),
                justification=self.bulk_justification.value(),
            )
            count = self._services.transactions.bulk_edit(self._selected_ids(), edit)
        except PersonalPulseError as exc:
            self.error.setText(str(exc))
            self.error.show()
            return
        for choice in (self.bulk_category, self.bulk_necessity, self.bulk_justification):
            choice.set_value(None)
        self.changed.emit(f"Updated {count} transaction{'s' if count != 1 else ''}")

    def edit_selected(self) -> None:
        ids = self._selected_ids()
        if len(ids) == 1:
            self.edit_requested.emit(ids[0])

    def delete_selected(self) -> None:
        ids = self._selected_ids()
        if not ids:
            return
        service = self._services.transactions
        try:
            try:
                count = service.delete(ids)
            except ConfirmationRequiredError as question:
                if not confirm(self, str(question), "Delete"):
                    return
                count = service.delete(ids, confirmed=True)
        except PersonalPulseError as exc:
            self.error.setText(str(exc))
            self.error.show()
            return
        self.changed.emit(f"Deleted {count} transaction{'s' if count != 1 else ''}")
