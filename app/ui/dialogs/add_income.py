"""Add or edit money received, whether earned or not."""

from __future__ import annotations

from PySide6.QtWidgets import QLabel, QWidget

from app.core.constants import CategoryType
from app.schemas.finance import TransactionInput, TransactionRead
from app.services.finance import FinanceServices
from app.ui.components.inputs import ChoiceBox, PlacePicker
from app.ui.dialogs.entry_dialog import EntryDialog


class AddIncomeDialog(EntryDialog):
    def __init__(
        self,
        services: FinanceServices,
        transaction: TransactionRead | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(services, "income", transaction, parent)
        categories = services.income.categories()
        self._earned = {c.id for c in categories if c.category_type is CategoryType.INCOME}
        self.category = ChoiceBox([(c.name, c.id) for c in categories])
        # A line between earned income and everything else.
        self.category.insertSeparator(len(self._earned))
        self.kind_hint = QLabel()
        self.kind_hint.setObjectName("hint")
        self.place = PlacePicker(services.transactions.accounts())

        self.form.addRow("Type", self.category)
        self.form.addRow("", self.kind_hint)
        self.form.addRow("Description", self.title)
        self.form.addRow("Received in", self.place)

        self.category.currentIndexChanged.connect(self._show_kind)
        self._add_common_rows()
        self._show_kind()

    def _show_kind(self) -> None:
        earned = self.category.value() in self._earned
        self.kind_hint.setText(
            "Counts as income" if earned else "Adds to your balance but does not count as income"
        )

    def _load(self, transaction: TransactionRead) -> None:
        self.category.set_value(transaction.category_id)
        self.place.set_place(transaction.account_id, transaction.envelope_id)

    def _prepare(self, amount_minor: int) -> TransactionInput:
        extra: dict[str, object] = {}
        if self._transaction is not None:
            # Not shown in this form, so they must survive the edit.
            extra = {
                "merchant": self._transaction.merchant,
                "payment_method": self._transaction.payment_method,
            }
        return self._services.income.prepare(
            category_id=self.category.value() or 0,
            account_id=self.place.account_id or 0,
            envelope_id=self.place.envelope_id,
            amount_minor=amount_minor,
            received_on=self.date.day(),
            title=self.title.text(),
            repeats_monthly=self.repeats.isChecked(),
            notes=self.notes.toPlainText(),
            status=self._status(amount_minor),
            **extra,
        )
