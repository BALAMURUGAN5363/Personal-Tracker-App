"""What the add and edit dialogs have in common."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from app.core.constants import TransactionStatus
from app.core.exceptions import PersonalPulseError, ValidationError
from app.schemas.finance import TransactionInput, TransactionRead
from app.services.finance import FinanceServices
from app.ui.components.inputs import AmountEdit, DateEdit


class EntryDialog(QDialog):
    """Adds transactions, or edits one when ``transaction`` is given.

    Subclasses add their fields, then implement :meth:`_prepare` and :meth:`_load`.
    Ctrl+S saves, Ctrl+Shift+S saves and starts another, Esc closes without saving.
    """

    saved = Signal(str)

    def __init__(
        self,
        services: FinanceServices,
        noun: str,
        transaction: TransactionRead | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._services = services
        self._noun = noun
        self._transaction = transaction
        self.setWindowTitle(f"{'Edit' if transaction else 'Add'} {noun}")
        self.setMinimumWidth(480)

        self.amount = AmountEdit()
        self.date = DateEdit()
        self.title = QLineEdit()
        self.title.setMaxLength(120)
        self.title.setPlaceholderText("Optional: uses the category name")
        self.repeats = QCheckBox("Repeats every month")
        self.notes = QPlainTextEdit()
        self.notes.setFixedHeight(56)
        self.notes.setTabChangesFocus(True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(14)
        self.form = QFormLayout()
        self.form.setHorizontalSpacing(16)
        self.form.setVerticalSpacing(10)
        self.form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        self.form.addRow("Amount (₹)", self.amount)
        self.form.addRow("Date", self.date)
        layout.addLayout(self.form)

        self.error = QLabel()
        self.error.setObjectName("errorText")
        self.error.setWordWrap(True)
        self.error.hide()
        layout.addWidget(self.error)

        buttons = QHBoxLayout()
        cancel = QPushButton("Cancel")
        cancel.setAutoDefault(False)
        cancel.clicked.connect(self.reject)
        self.save_another = QPushButton("Save && Add Another")
        self.save_another.setAutoDefault(False)
        self.save_another.setToolTip("Ctrl+Shift+S")
        self.save_another.clicked.connect(lambda: self._save(another=True))
        self.save_another.setVisible(transaction is None)
        self.save = QPushButton("Save")
        self.save.setObjectName("primary")
        self.save.setToolTip("Ctrl+S")
        self.save.setDefault(True)
        self.save.clicked.connect(lambda: self._save(another=False))
        buttons.addWidget(cancel)
        buttons.addStretch(1)
        buttons.addWidget(self.save_another)
        buttons.addWidget(self.save)
        layout.addLayout(buttons)

        QShortcut(QKeySequence("Ctrl+S"), self, lambda: self._save(another=False))
        if transaction is None:
            QShortcut(QKeySequence("Ctrl+Shift+S"), self, lambda: self._save(another=True))

    def _add_common_rows(self) -> None:
        self.form.addRow("Notes", self.notes)
        self.form.addRow("", self.repeats)
        if self._transaction is not None:
            self._load_common(self._transaction)
            self._load(self._transaction)
        self.amount.setFocus(Qt.FocusReason.OtherFocusReason)

    # --- For subclasses ---------------------------------------------------------------

    def _prepare(self, amount_minor: int) -> TransactionInput:
        """Build the entry from the form. May raise ``ValidationError``."""
        raise NotImplementedError

    def _load(self, transaction: TransactionRead) -> None:
        """Fill in the subclass's own fields."""
        raise NotImplementedError

    def _clear_for_next(self) -> None:
        """Empty what differs between entries, keeping the date, account and category."""
        self.amount.clear()
        self.title.clear()
        self.notes.clear()
        self.repeats.setChecked(False)

    # --- Saving -----------------------------------------------------------------------

    def _load_common(self, transaction: TransactionRead) -> None:
        self.amount.set_minor(transaction.amount_minor)
        self.date.set_day(transaction.transaction_date)
        self.title.setText(transaction.title)
        self.notes.setPlainText(transaction.notes or "")
        self.repeats.setChecked(transaction.is_recurring)

    def _status(self, amount_minor: int) -> TransactionStatus:
        """Keep the status of an entry being edited, unless a skipped one is now paid."""
        if self._transaction is None:
            return TransactionStatus.COMPLETED
        if self._transaction.status is TransactionStatus.SKIPPED and amount_minor:
            return TransactionStatus.COMPLETED
        return self._transaction.status

    def _save(self, *, another: bool) -> None:
        self.error.hide()
        transactions = self._services.transactions
        try:
            amount = self.amount.minor()
            if amount is None:
                raise ValidationError("Enter an amount", field="amount")
            entry = self._prepare(amount)
            if self._transaction is None:
                result = transactions.create(entry)
            else:
                result = transactions.update(self._transaction.id, entry)
        except PersonalPulseError as exc:
            self.error.setText(str(exc))
            self.error.show()
            if isinstance(exc, ValidationError) and exc.field in ("amount", "amount_minor"):
                self.amount.setFocus()
                self.amount.selectAll()
            return
        self.saved.emit(f"{'Updated' if self._transaction else 'Added'} “{result.title}”")
        if another:
            self._clear_for_next()
            self.amount.setFocus()
        else:
            self.accept()
