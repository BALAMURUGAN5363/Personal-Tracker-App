"""Form controls shared by the dialogs and the filter bar."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date
from typing import Any

from PySide6.QtCore import QDate, Signal
from PySide6.QtWidgets import QComboBox, QDateEdit, QHBoxLayout, QLineEdit, QSizePolicy, QWidget

from app.core.exceptions import MoneyError
from app.core.money_utils import from_minor, to_minor
from app.schemas.finance import AccountRead
from app.services.finance.balances import UNASSIGNED_NAME


class AmountEdit(QLineEdit):
    """An amount in rupees, read and set as paise."""

    def __init__(self, placeholder: str = "0.00") -> None:
        super().__init__()
        self.setPlaceholderText(placeholder)
        self.setMaxLength(24)

    def minor(self) -> int | None:
        """The amount in paise, or ``None`` if empty. Raises ``MoneyError`` if unreadable."""
        text = self.text().strip()
        if not text:
            return None
        try:
            return to_minor(text)
        except MoneyError as exc:
            raise MoneyError(f"{exc}. Enter an amount like 299.50", field="amount") from exc

    def set_minor(self, amount_minor: int) -> None:
        self.setText(str(from_minor(amount_minor)))


class DateEdit(QDateEdit):
    def __init__(self, day: date | None = None) -> None:
        super().__init__()
        self.setCalendarPopup(True)
        self.setDisplayFormat("dd MMM yyyy")
        self.set_day(day or date.today())

    def day(self) -> date:
        value = self.date()
        return date(value.year(), value.month(), value.day())

    def set_day(self, day: date) -> None:
        self.setDate(QDate(day.year, day.month, day.day))


class ChoiceBox(QComboBox):
    """A drop-down of (label, value) pairs, optionally starting with an "any" entry.

    Values are kept here and Qt only gets their position, because Qt would turn an enum
    member into a plain string.
    """

    def __init__(
        self, options: Iterable[tuple[str, Any]] = (), *, any_label: str | None = None
    ) -> None:
        super().__init__()
        self._any_label = any_label
        self._values: list[Any] = []
        self.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.setMinimumContentsLength(9)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.set_options(options)

    def set_options(self, options: Iterable[tuple[str, Any]]) -> None:
        """Replace the list, keeping the selected value if it is still there."""
        current = self.value()
        self.blockSignals(True)
        self.clear()
        self._values = []
        entries = list(options)
        if self._any_label is not None:
            entries.insert(0, (self._any_label, None))
        for position, (label, value) in enumerate(entries):
            self._values.append(value)
            self.addItem(label, position)
        self.set_value(current)
        self.blockSignals(False)

    def value(self) -> Any:
        position = self.currentData()
        return None if position is None else self._values[position]

    def set_value(self, value: Any) -> None:
        """Select ``value``, or the first entry if it is not in the list."""
        for index in range(self.count()):
            position = self.itemData(index)
            # Separators have no position.
            if position is not None and self._values[position] == value:
                self.setCurrentIndex(index)
                return
        self.setCurrentIndex(0 if self.count() else -1)


class PlacePicker(QWidget):
    """An account and, when it has them, one of its envelopes."""

    changed = Signal()

    def __init__(self, accounts: list[AccountRead], *, any_label: str | None = None) -> None:
        super().__init__()
        self._accounts = {account.id: account for account in accounts}
        self._filtering = any_label is not None
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        self.account = ChoiceBox([(a.name, a.id) for a in accounts], any_label=any_label)
        self.envelope = ChoiceBox(any_label="All envelopes" if self._filtering else UNASSIGNED_NAME)
        layout.addWidget(self.account, stretch=1)
        layout.addWidget(self.envelope, stretch=1)
        self.account.currentIndexChanged.connect(self._on_account)
        self.envelope.currentIndexChanged.connect(lambda _index: self.changed.emit())
        self._show_envelopes()

    @property
    def account_id(self) -> int | None:
        value: int | None = self.account.value()
        return value

    @property
    def envelope_id(self) -> int | None:
        value: int | None = self.envelope.value()
        return value

    def set_place(self, account_id: int | None, envelope_id: int | None = None) -> None:
        self.account.set_value(account_id)
        self.envelope.set_value(envelope_id)

    def _on_account(self) -> None:
        self._show_envelopes()
        self.changed.emit()

    def _show_envelopes(self) -> None:
        account = self._accounts.get(self.account_id) if self.account_id is not None else None
        envelopes = account.envelopes if account else []
        self.envelope.set_options([(e.name, e.id) for e in envelopes])
        self.envelope.setVisible(bool(envelopes))
