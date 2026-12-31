"""Set what each account held when tracking began."""

from __future__ import annotations

from datetime import date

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

from app.core.constants import AccountType
from app.core.exceptions import PersonalPulseError
from app.schemas.common import validated
from app.schemas.finance import OpeningBalance
from app.services.finance import FinanceServices
from app.services.finance.balances import UNASSIGNED_NAME
from app.ui.components.inputs import AmountEdit, DateEdit


class OpeningBalancesDialog(QDialog):
    def __init__(self, services: FinanceServices, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._services = services
        self.setWindowTitle("Opening balances")
        self.setMinimumWidth(460)
        accounts = services.transactions.accounts()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(14)
        intro = QLabel(
            "Enter what each account held at the start of this day. Later months carry "
            "forward on their own."
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)

        form = QFormLayout()
        form.setHorizontalSpacing(16)
        form.setVerticalSpacing(10)
        dates = [a.opening_balance_date for a in accounts if a.opening_balance_date]
        self.as_of = DateEdit(min(dates) if dates else date.today().replace(day=1))
        form.addRow("As of", self.as_of)
        # (account, envelope) -> (field, whether a positive amount means money owed)
        self.fields: dict[tuple[int, int | None], tuple[AmountEdit, bool]] = {}
        for account in accounts:
            owed = account.account_type is AccountType.CREDIT_CARD
            for envelope in account.envelopes:
                self._add_field(
                    form,
                    f"{account.name} · {envelope.name}",
                    (account.id, envelope.id),
                    envelope.opening_balance_minor,
                    owed=False,
                )
            name = account.name
            if account.envelopes:
                name += f" · {UNASSIGNED_NAME.lower()}"
            elif owed:
                name += " (amount owed)"
            self._add_field(
                form, name, (account.id, None), account.opening_balance_minor, owed=owed
            )
        layout.addLayout(form)

        self.error = QLabel()
        self.error.setObjectName("errorText")
        self.error.setWordWrap(True)
        self.error.hide()
        layout.addWidget(self.error)
        buttons = QHBoxLayout()
        cancel = QPushButton("Cancel")
        cancel.setAutoDefault(False)
        cancel.clicked.connect(self.reject)
        save = QPushButton("Save")
        save.setObjectName("primary")
        save.setDefault(True)
        save.clicked.connect(self.save)
        buttons.addWidget(cancel)
        buttons.addStretch(1)
        buttons.addWidget(save)
        layout.addLayout(buttons)
        QShortcut(QKeySequence("Ctrl+S"), self, self.save)

    def _add_field(
        self,
        form: QFormLayout,
        label: str,
        place: tuple[int, int | None],
        amount: int,
        *,
        owed: bool,
    ) -> None:
        field = AmountEdit()
        if amount:
            field.set_minor(-amount if owed else amount)
        self.fields[place] = (field, owed)
        form.addRow(label, field)

    def save(self) -> None:
        self.error.hide()
        try:
            balances = []
            for (account_id, envelope_id), (field, owed) in self.fields.items():
                amount = field.minor() or 0
                balances.append(
                    validated(
                        OpeningBalance,
                        account_id=account_id,
                        envelope_id=envelope_id,
                        amount_minor=-amount if owed else amount,
                    )
                )
            self._services.transactions.set_opening_balances(balances, self.as_of.day())
        except PersonalPulseError as exc:
            self.error.setText(str(exc))
            self.error.show()
            return
        self.accept()
