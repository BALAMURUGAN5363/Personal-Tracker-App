"""Add or edit a planned essential."""

from __future__ import annotations

from datetime import date

from PySide6.QtWidgets import QCheckBox, QLineEdit, QWidget

from app.core.constants import Frequency, Priority
from app.schemas.common import validated
from app.schemas.planning import EssentialInput, EssentialRead
from app.services.finance import FinanceServices
from app.ui import labels
from app.ui.components.inputs import AmountEdit, ChoiceBox, DateEdit
from app.ui.dialogs.form_dialog import FormDialog, required_amount

_WITHOUT_DUE_DAY = (Frequency.WEEKLY, Frequency.DAILY, Frequency.ONCE)


def due_day_choices() -> ChoiceBox:
    return ChoiceBox([(str(day), day) for day in range(1, 32)], any_label="Any day")


def due_day_applies(frequency: Frequency) -> bool:
    """Weekly and daily dates are counted from the start date instead."""
    return frequency not in _WITHOUT_DUE_DAY


class EssentialDialog(FormDialog):
    def __init__(
        self,
        services: FinanceServices,
        essential: EssentialRead | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__("Edit essential" if essential else "Add essential", parent)
        self._services = services
        self._essential = essential
        self.name = QLineEdit()
        self.name.setMaxLength(120)
        self.amount = AmountEdit()
        self.priority = ChoiceBox(labels.options(labels.PRIORITY))
        self.priority.set_value(Priority.P2_REQUIRED)
        self.category = ChoiceBox(
            [(c.name, c.id) for c in services.expenses.categories()], any_label="No category"
        )
        self.frequency = ChoiceBox(labels.options(labels.FREQUENCY))
        self.due_day = due_day_choices()
        self.start = DateEdit(date.today().replace(day=1))
        self.mandatory = QCheckBox("Mandatory (untick if the amount is flexible)")
        self.mandatory.setChecked(True)
        self.notes = QLineEdit()
        self.form.addRow("Name", self.name)
        self.form.addRow("Expected amount (₹)", self.amount)
        self.form.addRow("Priority", self.priority)
        self.form.addRow("Category", self.category)
        self.form.addRow("How often", self.frequency)
        self.form.addRow("Due day", self.due_day)
        self.form.addRow("Starting from", self.start)
        self.form.addRow("", self.mandatory)
        self.form.addRow("Notes", self.notes)
        self.frequency.currentIndexChanged.connect(self._show_due_day)
        if essential is not None:
            self.name.setText(essential.name)
            self.amount.set_minor(essential.expected_amount_minor)
            self.priority.set_value(essential.priority)
            self.category.set_value(essential.category_id)
            self.frequency.set_value(essential.frequency)
            self.due_day.set_value(essential.due_day)
            self.start.set_day(essential.start_date)
            self.mandatory.setChecked(essential.is_mandatory)
            self.notes.setText(essential.notes or "")
        self._show_due_day()

    def _show_due_day(self) -> None:
        self.form.setRowVisible(self.due_day, due_day_applies(self.frequency.value()))

    def _submit(self) -> tuple[str, bool]:
        frequency = self.frequency.value()
        data = validated(
            EssentialInput,
            name=self.name.text(),
            expected_amount_minor=required_amount(self.amount),
            priority=self.priority.value(),
            category_id=self.category.value(),
            frequency=frequency,
            due_day=self.due_day.value() if due_day_applies(frequency) else None,
            start_date=self.start.day(),
            is_mandatory=self.mandatory.isChecked(),
            notes=self.notes.text(),
        )
        if self._essential is None:
            self._services.essentials.create(data)
            return f"Added “{data.name}”", False
        self._services.essentials.update(self._essential.id, data)
        return f"Updated “{data.name}”", False
