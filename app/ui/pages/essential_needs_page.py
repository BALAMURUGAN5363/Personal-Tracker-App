"""The top-of-month block of repeating payments, and the planned essentials."""

from __future__ import annotations

from datetime import date

from PySide6.QtWidgets import QCheckBox, QHBoxLayout

from app.core.constants import MOVEMENT_TYPES, DueState, Frequency
from app.core.date_utils import DateRange, month_range
from app.core.money_utils import format_inr
from app.schemas.planning import (
    CommitmentRead,
    CommitmentsMonth,
    DueStanding,
    EssentialRead,
    EssentialsMonth,
)
from app.services.finance import FinanceServices
from app.services.finance.schedule import payment_day
from app.ui import labels
from app.ui.components.record_table import RecordTable, TableColumn
from app.ui.dialogs.commitment_dialog import CommitmentDialog
from app.ui.dialogs.essential_dialog import EssentialDialog
from app.ui.dialogs.payment_dialog import NewPayment, PaymentDialog, PaymentSetup
from app.ui.pages.planning_page import PlanningPage, action_row, button
from app.ui.styles.tokens import Tokens

_UNPAID = (DueState.DUE, DueState.PARTLY_PAID, DueState.OVERDUE)


def _state_text(standing: DueStanding) -> str:
    text = labels.DUE_STATE[standing.state]
    if standing.times_due > 1:
        text += f" ({standing.times_settled} of {standing.times_due})"
    return text


def _due_text(frequency: Frequency, due_day: int | None, standing: DueStanding) -> str:
    if standing.due_on is None:
        return ""
    monthly = frequency not in (Frequency.DAILY, Frequency.WEEKLY, Frequency.ONCE)
    if monthly and due_day is None:
        return "Any day"
    return f"{standing.due_on.day} {standing.due_on:%b}"


def _amount_text(amount_minor: int) -> str:
    return format_inr(amount_minor) if amount_minor else "Varies"


def _state_tone(standing: DueStanding) -> str | None:
    return labels.DUE_TONE.get(standing.state)


class EssentialNeedsPage(PlanningPage[FinanceServices]):
    def __init__(self, services: FinanceServices, tokens: Tokens) -> None:
        super().__init__(services, tokens)
        self._month = date.today().replace(day=1)
        self.commitment_data: CommitmentsMonth | None = None
        self.data: EssentialsMonth | None = None

        self.cards = self._add_cards(
            {
                "coverage": "Essential coverage",
                "expected": "Expected essentials",
                "remaining": "Essentials left to pay",
            }
        )
        options = QHBoxLayout()
        options.addStretch(1)
        self.show_stopped = QCheckBox("Show stopped items")
        self.show_stopped.toggled.connect(lambda: self.refresh(self._month))
        options.addWidget(self.show_stopped)
        self.content.addLayout(options)

        # Commitments.
        self.add_commitment = button("Add commitment", self.new_commitment, primary=True)
        layout = self._add_section("Monthly commitments", self.add_commitment)
        self.commitments: RecordTable[CommitmentRead] = RecordTable(
            [
                TableColumn("Name", 170, lambda r: _named(r.title, r.is_active)),
                TableColumn("Due", 80, _commitment_due),
                TableColumn(
                    "Status",
                    110,
                    lambda r: _state_text(r.standing),
                    tone=lambda r: _state_tone(r.standing),
                ),
                TableColumn("Amount", 115, lambda r: _amount_text(r.amount_minor), is_amount=True),
                TableColumn(
                    "Paid", 115, lambda r: format_inr(r.standing.paid_minor), is_amount=True
                ),
                TableColumn("Paid from", 200, lambda r: r.place),
                TableColumn("Repeats", 120, lambda r: labels.FREQUENCY[r.details.frequency]),
            ],
            "Add recharges, premiums, loan dues and other payments that come round every month",
        )
        self.commitments.tones = tokens.tones
        layout.addWidget(self.commitments)
        self.commitment_totals = self._hint()
        self.pay_commitment = button("Mark paid…", self.open_commitment_payment)
        self.skip_commitment = button("Skip this month", self._skip)
        self.unpay_commitment = button("Mark unpaid", self._unpay_commitment)
        self.edit_commitment = button("Edit", self.open_commitment)
        self.stop_commitment = button("Stop", self._toggle_commitment)
        self.delete_commitment = button("Delete", self._delete_commitment)
        self._commitment_buttons = (
            self.pay_commitment,
            self.skip_commitment,
            self.unpay_commitment,
            self.edit_commitment,
            self.stop_commitment,
            self.delete_commitment,
        )
        layout.addLayout(action_row(self.commitment_totals, self._commitment_buttons))
        self.commitments.selection_changed.connect(self._show_actions)
        self.commitments.activated_row.connect(self.open_commitment)

        # Essentials.
        self.add_essential = button("Add essential", self.new_essential, primary=True)
        layout = self._add_section("Planned essentials", self.add_essential)
        self.essentials: RecordTable[EssentialRead] = RecordTable(
            [
                TableColumn("Name", 170, lambda r: _named(r.name, r.is_active)),
                TableColumn("Priority", 115, lambda r: labels.PRIORITY[r.priority]),
                TableColumn("Due", 80, lambda r: _due_text(r.frequency, r.due_day, r.standing)),
                TableColumn(
                    "Status",
                    110,
                    lambda r: _state_text(r.standing),
                    tone=lambda r: _state_tone(r.standing),
                ),
                TableColumn(
                    "Expected", 115, lambda r: format_inr(r.expected_amount_minor), is_amount=True
                ),
                TableColumn(
                    "Paid", 115, lambda r: format_inr(r.standing.paid_minor), is_amount=True
                ),
                TableColumn("Type", 95, lambda r: "Mandatory" if r.is_mandatory else "Flexible"),
                TableColumn("Repeats", 120, lambda r: labels.FREQUENCY[r.frequency]),
            ],
            "List what must be covered each month, such as groceries, rent and medicines",
        )
        self.essentials.tones = tokens.tones
        layout.addWidget(self.essentials)
        self.essential_totals = self._hint()
        self.pay_essential = button("Mark paid…", self.open_essential_payment)
        self.unpay_essential = button("Mark unpaid", self._unpay_essential)
        self.edit_essential = button("Edit", self.open_essential)
        self.stop_essential = button("Stop", self._toggle_essential)
        self.delete_essential = button("Delete", self._delete_essential)
        self._essential_buttons = (
            self.pay_essential,
            self.unpay_essential,
            self.edit_essential,
            self.stop_essential,
            self.delete_essential,
        )
        layout.addLayout(action_row(self.essential_totals, self._essential_buttons))
        self.essentials.selection_changed.connect(self._show_actions)
        self.essentials.activated_row.connect(self.open_essential)
        self.content.addStretch(1)
        self._show_actions()

    # --- Showing ----------------------------------------------------------------------

    def set_theme(self, tokens: Tokens) -> None:
        super().set_theme(tokens)
        self.commitments.tones = self.essentials.tones = tokens.tones
        self.refresh(self._month)

    def refresh(self, month: date) -> None:
        self._month = month
        self.commitment_data = commitments = self._services.recurring.month(month)
        self.data = data = self._services.essentials.month(month)
        stopped = self.show_stopped.isChecked()
        self.commitments.set_records(
            [r for r in commitments.rows if stopped or r.is_active], lambda r: r.id
        )
        self.essentials.set_records(
            [r for r in data.rows if stopped or r.is_active], lambda r: r.id
        )
        ratio = data.coverage_ratio
        self.cards["coverage"].show_value(
            "N/A" if ratio is None else f"{ratio}×",
            "No essentials due this month"
            if ratio is None
            else f"Income {format_inr(data.income_minor)} ÷ expected essentials",
            negative=ratio is not None and ratio < 1,
        )
        self.cards["expected"].show_value(
            format_inr(data.expected_minor), f"{format_inr(data.mandatory_minor)} is mandatory"
        )
        self.cards["remaining"].show_value(
            format_inr(data.remaining_minor), f"{format_inr(data.paid_minor)} paid so far"
        )
        self.commitment_totals.setText(
            f"{format_inr(commitments.paid_minor)} paid, "
            f"{format_inr(commitments.remaining_minor)} left to pay"
        )
        self.essential_totals.setText(
            f"{format_inr(data.paid_minor)} paid of {format_inr(data.expected_minor)}"
        )

    def _show_actions(self) -> None:
        commitment = self.commitments.current()
        for item in self._commitment_buttons:
            item.setEnabled(commitment is not None)
        if commitment is not None:
            unpaid = commitment.standing.state in _UNPAID
            self.pay_commitment.setEnabled(unpaid or commitment.standing.state is DueState.NOT_DUE)
            self.skip_commitment.setEnabled(unpaid)
            self.unpay_commitment.setEnabled(bool(commitment.standing.transaction_ids))
        self.stop_commitment.setText("Stop" if not commitment or commitment.is_active else "Resume")
        essential = self.essentials.current()
        for item in self._essential_buttons:
            item.setEnabled(essential is not None)
        if essential is not None:
            state = essential.standing.state
            self.pay_essential.setEnabled(state in (*_UNPAID, DueState.NOT_DUE))
            self.unpay_essential.setEnabled(bool(essential.standing.transaction_ids))
        self.stop_essential.setText("Stop" if not essential or essential.is_active else "Resume")

    # --- Commitments ------------------------------------------------------------------

    def new_commitment(self) -> CommitmentDialog:
        return self._open(CommitmentDialog(self._services, parent=self))

    def open_commitment(self) -> CommitmentDialog | None:
        row = self.commitments.current()
        return self._open(CommitmentDialog(self._services, row, self)) if row else None

    def open_commitment_payment(self) -> PaymentDialog | None:
        row = self.commitments.current()
        if row is None:
            return None
        service, entry, period = self._services.recurring, row.details.entry, self._period

        def record(payment: NewPayment) -> None:
            place = (
                {}
                if entry.transaction_type in MOVEMENT_TYPES
                else {"account_id": payment.account_id, "envelope_id": payment.envelope_id}
            )
            service.pay(row.id, amount_minor=payment.amount_minor, paid_on=payment.day, **place)

        setup = PaymentSetup(
            name=row.title,
            amount_minor=row.amount_minor,
            day=payment_day(row.standing.due_on, period, date.today()),
            candidates=self._services.transactions.payment_candidates(
                "recurring_id", period, name=row.title, amount_minor=row.amount_minor
            ),
            record=record,
            link=lambda transaction_id: service.link(row.id, transaction_id),
            account_id=entry.account_id,
            envelope_id=entry.envelope_id,
            fixed_place=row.place if entry.transaction_type in MOVEMENT_TYPES else None,
        )
        return self._open(PaymentDialog(setup, self._services.transactions.accounts(), self))

    def _skip(self) -> None:
        if row := self.commitments.current():
            self._run(
                lambda: self._services.recurring.skip(row.id, self._month),
                f"Skipped “{row.title}” for {labels.format_month(self._month)}",
                can_undo=True,
            )

    def _unpay_commitment(self) -> None:
        if row := self.commitments.current():
            self._run(
                lambda: self._services.recurring.mark_unpaid(row.id, self._month),
                f"“{row.title}” is unpaid again. Its payment is still in your transactions",
                can_undo=True,
            )

    def _toggle_commitment(self) -> None:
        if row := self.commitments.current():
            self._run(
                lambda: self._services.recurring.set_active(row.id, not row.is_active),
                f"{'Stopped' if row.is_active else 'Resumed'} “{row.title}”",
            )

    def _delete_commitment(self) -> None:
        if row := self.commitments.current():
            self._delete(self._services.recurring.delete, row.id, row.title)

    # --- Essentials -------------------------------------------------------------------

    def new_essential(self) -> EssentialDialog:
        return self._open(EssentialDialog(self._services, parent=self))

    def open_essential(self) -> EssentialDialog | None:
        row = self.essentials.current()
        return self._open(EssentialDialog(self._services, row, self)) if row else None

    def open_essential_payment(self) -> PaymentDialog | None:
        row = self.essentials.current()
        if row is None:
            return None
        service = self._services.essentials
        setup = PaymentSetup(
            name=row.name,
            amount_minor=row.expected_amount_minor,
            day=payment_day(row.standing.due_on, self._period, date.today()),
            candidates=self._services.transactions.payment_candidates(
                "essential_need_id",
                self._period,
                name=row.name,
                amount_minor=row.expected_amount_minor,
            ),
            record=lambda payment: service.pay(
                row.id,
                amount_minor=payment.amount_minor,
                paid_on=payment.day,
                account_id=payment.account_id,
                envelope_id=payment.envelope_id,
            ),
            link=lambda transaction_id: service.link(row.id, transaction_id),
        )
        return self._open(PaymentDialog(setup, self._services.transactions.accounts(), self))

    def _unpay_essential(self) -> None:
        if row := self.essentials.current():
            self._run(
                lambda: self._services.essentials.mark_unpaid(row.id, self._month),
                f"“{row.name}” is unpaid again. Its payment is still in your transactions",
                can_undo=True,
            )

    def _toggle_essential(self) -> None:
        if row := self.essentials.current():
            self._run(
                lambda: self._services.essentials.set_active(row.id, not row.is_active),
                f"{'Stopped' if row.is_active else 'Resumed'} “{row.name}”",
            )

    def _delete_essential(self) -> None:
        if row := self.essentials.current():
            self._delete(self._services.essentials.delete, row.id, row.name)

    @property
    def _period(self) -> DateRange:
        return month_range(self._month)


def _named(name: str, active: bool) -> str:
    return name if active else f"{name} (stopped)"


def _commitment_due(row: CommitmentRead) -> str:
    return _due_text(row.details.frequency, row.details.due_day, row.standing)
