"""Add or edit a transfer between accounts or envelopes, or a card bill payment."""

from __future__ import annotations

from PySide6.QtWidgets import QLabel, QWidget

from app.core.constants import AccountType
from app.schemas.finance import TransactionInput, TransactionRead
from app.services.finance import FinanceServices
from app.ui.components.inputs import ChoiceBox, PlacePicker
from app.ui.dialogs.entry_dialog import EntryDialog


class AddTransferDialog(EntryDialog):
    def __init__(
        self,
        services: FinanceServices,
        transaction: TransactionRead | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(services, "transfer", transaction, parent)
        accounts = services.transactions.accounts()
        self._cards = {a.id for a in accounts if a.account_type is AccountType.CREDIT_CARD}
        self._by_key = {c.system_key: c.id for c in services.cashflow.transfer_categories()}
        self._chose_category = False

        self.source = PlacePicker(accounts)
        self.target = PlacePicker(accounts)
        if len(accounts) > 1:
            self.target.set_place(accounts[1].id)
        self.category = ChoiceBox([(c.name, c.id) for c in services.cashflow.transfer_categories()])
        self.kind_hint = QLabel()
        self.kind_hint.setObjectName("hint")

        self.form.addRow("From", self.source)
        self.form.addRow("To", self.target)
        self.form.addRow("", self.kind_hint)
        self.form.addRow("Category", self.category)
        self.form.addRow("Description", self.title)

        self.category.activated.connect(self._on_category_chosen)
        self.source.changed.connect(self._on_places_changed)
        self.target.changed.connect(self._on_places_changed)
        self._add_common_rows()
        self._on_places_changed()

    def _on_category_chosen(self) -> None:
        self._chose_category = True

    def _on_places_changed(self) -> None:
        source, target = self.source.account_id, self.target.account_id
        self.kind_hint.setText(
            "Pays the card bill. The purchases were already counted as spending"
            if target in self._cards
            else "Does not count as income or spending"
        )
        if not self._chose_category and source is not None and target is not None:
            key = self._services.cashflow.suggest_transfer_category(source, target)
            self.category.set_value(self._by_key.get(key))

    def _load(self, transaction: TransactionRead) -> None:
        self._chose_category = True
        self.source.set_place(transaction.account_id, transaction.envelope_id)
        self.target.set_place(transaction.to_account_id, transaction.to_envelope_id)
        self.category.set_value(transaction.category_id)

    def _clear_for_next(self) -> None:
        super()._clear_for_next()
        self._chose_category = False
        self._on_places_changed()

    def _prepare(self, amount_minor: int) -> TransactionInput:
        extra: dict[str, object] = {}
        if self._transaction is not None:
            # Not shown in this form, so they must survive the edit.
            extra = {
                "merchant": self._transaction.merchant,
                "payment_method": self._transaction.payment_method,
            }
        return self._services.cashflow.prepare_transfer(
            from_account_id=self.source.account_id or 0,
            from_envelope_id=self.source.envelope_id,
            to_account_id=self.target.account_id or 0,
            to_envelope_id=self.target.envelope_id,
            amount_minor=amount_minor,
            moved_on=self.date.day(),
            category_id=self.category.value(),
            title=self.title.text(),
            repeats_monthly=self.repeats.isChecked(),
            notes=self.notes.toPlainText(),
            status=self._status(amount_minor),
            **extra,
        )
