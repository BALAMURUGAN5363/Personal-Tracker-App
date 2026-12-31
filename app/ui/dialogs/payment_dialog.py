"""Pay a commitment, essential or goal, or match it to an entry already in the ledger."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from enum import StrEnum

from PySide6.QtWidgets import QButtonGroup, QLabel, QRadioButton, QVBoxLayout, QWidget

from app.core.exceptions import ValidationError
from app.core.money_utils import format_inr
from app.schemas.finance import AccountRead, TransactionRead
from app.ui.components.inputs import AmountEdit, ChoiceBox, DateEdit, PlacePicker
from app.ui.dialogs.form_dialog import FormDialog, required_amount
from app.ui.labels import format_date


class PaymentMode(StrEnum):
    RECORD = "Record a new payment"
    LINK = "Use a payment I already recorded"
    NOTE = "Only update the progress"
    WITHDRAW = "Take money back out"


@dataclass(frozen=True, slots=True)
class NewPayment:
    amount_minor: int
    day: date
    account_id: int
    envelope_id: int | None


@dataclass(frozen=True, slots=True)
class PaymentSetup:
    """What the dialog starts with and which service calls it makes."""

    name: str
    amount_minor: int
    day: date
    candidates: list[TransactionRead]
    record: Callable[[NewPayment], object]
    link: Callable[[int], object]
    account_id: int | None = None
    envelope_id: int | None = None
    # A transfer has two ends, so its accounts come from the commitment itself.
    fixed_place: str | None = None
    note: Callable[[int, date], object] | None = None
    withdraw: Callable[[int, date], object] | None = None
    first_mode: PaymentMode = PaymentMode.RECORD
    hint: str = field(default="The date decides which month this counts for.")


class PaymentDialog(FormDialog):
    def __init__(
        self, setup: PaymentSetup, accounts: list[AccountRead], parent: QWidget | None = None
    ) -> None:
        super().__init__(f"Payment for {setup.name}", parent)
        self._setup = setup
        self._group = QButtonGroup(self)
        self.modes: dict[PaymentMode, QRadioButton] = {}
        choices = QVBoxLayout()
        choices.setSpacing(8)
        for mode in PaymentMode:
            if (mode is PaymentMode.NOTE and setup.note is None) or (
                mode is PaymentMode.WITHDRAW and setup.withdraw is None
            ):
                continue
            button = QRadioButton(mode.value)
            self.modes[mode] = button
            self._group.addButton(button)
            choices.addWidget(button)
            button.toggled.connect(self._show_mode)
        self.modes[PaymentMode.LINK].setEnabled(bool(setup.candidates))
        if not setup.candidates:
            self.modes[PaymentMode.LINK].setToolTip("No unmatched payments in this period")

        self.amount = AmountEdit()
        if setup.amount_minor:
            self.amount.set_minor(setup.amount_minor)
        self.date = DateEdit(setup.day)
        self.place = PlacePicker(accounts)
        if setup.account_id is not None:
            self.place.set_place(setup.account_id, setup.envelope_id)
        self.fixed_place = QLabel(setup.fixed_place or "")
        self.payment = ChoiceBox([(_describe(row), row.id) for row in setup.candidates])
        self.hint = QLabel()
        self.hint.setObjectName("hint")
        self.hint.setWordWrap(True)

        self.form.addRow(choices)
        self.form.addRow("Payment", self.payment)
        self.form.addRow("Amount (₹)", self.amount)
        self.form.addRow("Date", self.date)
        self.form.addRow("Paid from", self.place)
        self.form.addRow("Paid from", self.fixed_place)
        self.form.addRow("", self.hint)
        self.modes[setup.first_mode].setChecked(True)
        self._show_mode()
        self.amount.setFocus()
        self.amount.selectAll()

    @property
    def mode(self) -> PaymentMode:
        return next(
            (mode for mode, button in self.modes.items() if button.isChecked()),
            self._setup.first_mode,
        )

    def _show_mode(self) -> None:
        mode = self.mode
        linking, recording = mode is PaymentMode.LINK, mode is PaymentMode.RECORD
        fixed = self._setup.fixed_place is not None
        self.form.setRowVisible(self.payment, linking)
        self.form.setRowVisible(self.amount, not linking)
        self.form.setRowVisible(self.date, not linking)
        self.form.setRowVisible(self.place, recording and not fixed)
        self.form.setRowVisible(self.fixed_place, recording and fixed)
        self.hint.setText(
            self._setup.hint
            if recording
            else "No new transaction is added, and account balances do not change."
        )

    def _submit(self) -> tuple[str, bool]:
        setup, mode = self._setup, self.mode
        if mode is PaymentMode.LINK:
            chosen = self.payment.value()
            if chosen is None:
                raise ValidationError("Choose a payment")
            setup.link(chosen)
            return f"Matched a payment to “{setup.name}”", True
        amount = required_amount(self.amount)
        if mode is PaymentMode.RECORD:
            setup.record(
                NewPayment(
                    amount, self.date.day(), self.place.account_id or 0, self.place.envelope_id
                )
            )
            return f"Paid {format_inr(amount)} for “{setup.name}”", True
        if mode is PaymentMode.NOTE:
            assert setup.note is not None
            setup.note(amount, self.date.day())
            return f"Added {format_inr(amount)} to “{setup.name}”", False
        assert setup.withdraw is not None
        setup.withdraw(amount, self.date.day())
        return f"Took {format_inr(amount)} out of “{setup.name}”", False


def _describe(row: TransactionRead) -> str:
    return f"{format_date(row.transaction_date)} · {row.title} · {format_inr(row.amount_minor)}"
