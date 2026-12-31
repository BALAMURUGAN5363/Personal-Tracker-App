"""Add or edit an expense, including credit card purchases."""

from __future__ import annotations

from PySide6.QtWidgets import QLabel, QLineEdit, QWidget

from app.core.constants import AccountType, Justification, Necessity, PaymentMethod
from app.schemas.finance import TransactionInput, TransactionRead
from app.services.finance import FinanceServices
from app.ui import labels
from app.ui.components.inputs import ChoiceBox, PlacePicker
from app.ui.dialogs.entry_dialog import EntryDialog


class AddExpenseDialog(EntryDialog):
    def __init__(
        self,
        services: FinanceServices,
        transaction: TransactionRead | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(services, "expense", transaction, parent)
        categories = services.expenses.categories()
        accounts = services.transactions.accounts()
        self._usual_necessity = {c.id: c.default_necessity for c in categories}
        self._cards = {a.id for a in accounts if a.account_type is AccountType.CREDIT_CARD}
        self._chose_necessity = False

        self.category = ChoiceBox(
            [(c.name, c.id) for c in categories], any_label="Choose a category"
        )
        self.necessity = ChoiceBox(labels.options(labels.NECESSITY))
        self.necessity.set_value(Necessity.UNCLASSIFIED)
        self.justification = ChoiceBox(labels.options(labels.JUSTIFICATION))
        self.justification.set_value(Justification.NEEDS_REVIEW)
        self.place = PlacePicker(accounts)
        self.card_hint = QLabel("Counted as spending now, not when you pay the bill")
        self.card_hint.setObjectName("hint")
        self.merchant = QLineEdit()
        self.merchant.setMaxLength(120)
        self.payment_method = ChoiceBox(
            labels.options(labels.PAYMENT_METHOD), any_label="Not specified"
        )

        self.tags = QLineEdit()
        self.tags.setPlaceholderText("Separate with commas, such as: impulse, gift")

        self.form.addRow("Category", self.category)
        self.form.addRow("Description", self.title)
        self.form.addRow("Merchant", self.merchant)
        self.form.addRow("Paid from", self.place)
        self.form.addRow("", self.card_hint)
        self.form.addRow("Payment method", self.payment_method)
        self.form.addRow("Necessity", self.necessity)
        self.form.addRow("Justification", self.justification)
        self.form.addRow("Tags", self.tags)

        self.category.currentIndexChanged.connect(self._suggest_necessity)
        # "activated" fires only for the user's own choices.
        self.necessity.activated.connect(self._on_necessity_chosen)
        self.place.changed.connect(self._show_card_state)
        self._add_common_rows()
        self._show_card_state()

    def _on_necessity_chosen(self) -> None:
        self._chose_necessity = True

    def _suggest_necessity(self) -> None:
        if not self._chose_necessity:
            usual = self._usual_necessity.get(self.category.value(), Necessity.UNCLASSIFIED)
            self.necessity.set_value(usual)

    def _show_card_state(self) -> None:
        on_card = self.place.account_id in self._cards
        self.form.setRowVisible(self.card_hint, on_card)
        self.payment_method.setEnabled(not on_card)
        if on_card:
            self.payment_method.set_value(PaymentMethod.CREDIT_CARD)
        elif self.payment_method.value() is PaymentMethod.CREDIT_CARD:
            self.payment_method.set_value(None)

    def _load(self, transaction: TransactionRead) -> None:
        self._chose_necessity = True
        self.category.set_value(transaction.category_id)
        self.necessity.set_value(transaction.necessity)
        self.justification.set_value(transaction.justification)
        self.place.set_place(transaction.account_id, transaction.envelope_id)
        self.merchant.setText(transaction.merchant or "")
        self.payment_method.set_value(transaction.payment_method)
        self.tags.setText(", ".join(transaction.tags))

    def _clear_for_next(self) -> None:
        super()._clear_for_next()
        self.merchant.clear()
        self.tags.clear()
        self.justification.set_value(Justification.NEEDS_REVIEW)
        self._chose_necessity = False
        self._suggest_necessity()

    def _prepare(self, amount_minor: int) -> TransactionInput:
        return self._services.expenses.prepare(
            account_id=self.place.account_id or 0,
            envelope_id=self.place.envelope_id,
            amount_minor=amount_minor,
            spent_on=self.date.day(),
            title=self.title.text(),
            category_id=self.category.value(),
            necessity=self.necessity.value(),
            justification=self.justification.value(),
            merchant=self.merchant.text(),
            payment_method=self.payment_method.value(),
            repeats_monthly=self.repeats.isChecked(),
            notes=self.notes.toPlainText(),
            tags=tuple(tag for text in self.tags.text().split(",") if (tag := text.strip())),
            status=self._status(amount_minor),
        )
