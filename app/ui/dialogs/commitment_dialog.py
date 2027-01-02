"""Add or edit a repeating commitment, such as a recharge, premium or loan due."""

from __future__ import annotations

from datetime import date

from PySide6.QtWidgets import QCheckBox, QHBoxLayout, QLineEdit, QWidget

from app.core.constants import MOVEMENT_TYPES, TransactionStatus
from app.core.exceptions import ValidationError
from app.schemas.common import validated
from app.schemas.finance import TransactionInput
from app.schemas.planning import CommitmentInput, CommitmentRead
from app.services.finance import FinanceServices
from app.ui import labels
from app.ui.components.inputs import AmountEdit, ChoiceBox, DateEdit, PlacePicker
from app.ui.dialogs.essential_dialog import due_day_applies, due_day_choices
from app.ui.dialogs.form_dialog import FormDialog


class CommitmentDialog(FormDialog):
    def __init__(
        self,
        services: FinanceServices,
        commitment: CommitmentRead | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__("Edit commitment" if commitment else "Add commitment", parent)
        self._services = services
        self._commitment = commitment
        accounts = services.transactions.accounts()
        self.name = QLineEdit()
        self.name.setMaxLength(120)
        self.amount = AmountEdit("Leave empty if it varies")
        self.moves_money = ChoiceBox([("Expense", False), ("Transfer or card bill", True)])
        self.source = PlacePicker(accounts)
        self.target = PlacePicker(accounts)
        if len(accounts) > 1:
            self.target.set_place(accounts[1].id)
        self.category = ChoiceBox(
            [(c.name, c.id) for c in services.expenses.categories()], any_label="No category"
        )
        self.frequency = ChoiceBox(labels.options(labels.FREQUENCY))
        self.due_day = due_day_choices()
        self.start = DateEdit(date.today().replace(day=1))
        self.has_end = QCheckBox("Ends on")
        self.end = DateEdit()
        ending = QHBoxLayout()
        ending.addWidget(self.has_end)
        ending.addWidget(self.end, stretch=1)

        self.form.addRow("Name", self.name)
        self.form.addRow("Amount (₹)", self.amount)
        self.form.addRow("Kind", self.moves_money)
        self.form.addRow("Paid from", self.source)
        self.form.addRow("Paid to", self.target)
        self.form.addRow("Category", self.category)
        self.form.addRow("How often", self.frequency)
        self.form.addRow("Due day", self.due_day)
        self.form.addRow("Starting from", self.start)
        self.form.addRow("", ending)
        self.moves_money.currentIndexChanged.connect(self._show_rows)
        self.frequency.currentIndexChanged.connect(self._show_rows)
        self.has_end.toggled.connect(self.end.setEnabled)
        self.end.setEnabled(False)
        if commitment is not None:
            self._load(commitment.details)
        self._show_rows()

    def _load(self, details: CommitmentInput) -> None:
        entry = details.entry
        self.name.setText(entry.title)
        if entry.amount_minor:
            self.amount.set_minor(entry.amount_minor)
        self.moves_money.set_value(entry.transaction_type in MOVEMENT_TYPES)
        self.source.set_place(entry.account_id, entry.envelope_id)
        if entry.to_account_id is not None:
            self.target.set_place(entry.to_account_id, entry.to_envelope_id)
        self.category.set_value(entry.category_id)
        self.frequency.set_value(details.frequency)
        self.due_day.set_value(details.due_day)
        self.start.set_day(details.start_date)
        self.has_end.setChecked(details.end_date is not None)
        if details.end_date is not None:
            self.end.set_day(details.end_date)

    def _show_rows(self) -> None:
        moving = self.moves_money.value()
        self.form.setRowVisible(self.target, moving)
        self.form.setRowVisible(self.category, not moving)
        self.form.setRowVisible(self.due_day, due_day_applies(self.frequency.value()))

    def _entry(self) -> TransactionInput:
        """The template payment. Its type follows from the kind and the accounts."""
        name = self.name.text().strip()
        if not name:
            raise ValidationError("Enter a name")
        amount = self.amount.minor() or 0
        details: dict[str, object] = {
            "title": name,
            "amount_minor": amount,
            "status": TransactionStatus.COMPLETED if amount else TransactionStatus.SKIPPED,
        }
        old = self._commitment.details.entry if self._commitment else None
        if old is not None:
            # Not shown in this form, so they must survive the edit.
            details |= {"merchant": old.merchant, "notes": old.notes}
            details["payment_method"] = old.payment_method
        moving = self.moves_money.value()
        same_kind = old is not None and (old.transaction_type in MOVEMENT_TYPES) == moving
        if moving:
            keep = same_kind and old is not None and old.to_account_id == self.target.account_id
            return self._services.cashflow.prepare_transfer(
                from_account_id=self.source.account_id or 0,
                from_envelope_id=self.source.envelope_id,
                to_account_id=self.target.account_id or 0,
                to_envelope_id=self.target.envelope_id,
                moved_on=self.start.day(),
                category_id=old.category_id if keep and old is not None else None,
                **details,  # type: ignore[arg-type]
            )
        if same_kind and old is not None:
            details["justification"] = old.justification
            if old.category_id == self.category.value():
                details["necessity"] = old.necessity
        return self._services.expenses.prepare(
            account_id=self.source.account_id or 0,
            envelope_id=self.source.envelope_id,
            spent_on=self.start.day(),
            category_id=self.category.value(),
            **details,  # type: ignore[arg-type]
        )

    def _submit(self) -> tuple[str, bool]:
        frequency = self.frequency.value()
        data = validated(
            CommitmentInput,
            entry=self._entry(),
            frequency=frequency,
            due_day=self.due_day.value() if due_day_applies(frequency) else None,
            start_date=self.start.day(),
            end_date=self.end.day() if self.has_end.isChecked() else None,
        )
        if self._commitment is None:
            self._services.recurring.create(data)
            return f"Added “{data.entry.title}”", False
        self._services.recurring.update(self._commitment.id, data)
        return f"Updated “{data.entry.title}”", False
