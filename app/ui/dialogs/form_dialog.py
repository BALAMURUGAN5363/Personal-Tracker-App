"""A form with an error line, Cancel and Save, for the planning pages."""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from app.core.exceptions import PersonalPulseError, ValidationError
from app.ui.components.inputs import AmountEdit


class FormDialog(QDialog):
    """Subclasses add rows to ``form`` and implement :meth:`_submit`."""

    # The message to show, and whether Ctrl+Z can reverse what was saved.
    saved = Signal(str, bool)

    def __init__(self, title: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(480)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(14)
        self.form = QFormLayout()
        self.form.setHorizontalSpacing(16)
        self.form.setVerticalSpacing(10)
        self.form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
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
        self.save = QPushButton("Save")
        self.save.setObjectName("primary")
        self.save.setToolTip("Ctrl+S")
        self.save.setDefault(True)
        self.save.clicked.connect(self._save)
        buttons.addWidget(cancel)
        buttons.addStretch(1)
        buttons.addWidget(self.save)
        layout.addLayout(buttons)
        QShortcut(QKeySequence("Ctrl+S"), self, self._save)

    def _submit(self) -> tuple[str, bool]:
        """Save and return the ``saved`` arguments. May raise ``PersonalPulseError``."""
        raise NotImplementedError

    def _save(self) -> None:
        self.error.hide()
        try:
            message, can_undo = self._submit()
        except PersonalPulseError as exc:
            self.error.setText(str(exc))
            self.error.show()
            return
        self.saved.emit(message, can_undo)
        self.accept()


def required_amount(edit: AmountEdit, message: str = "Enter an amount") -> int:
    amount = edit.minor()
    if amount is None:
        raise ValidationError(message, field="amount")
    return amount
