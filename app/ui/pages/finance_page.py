"""The Finance section: its header, period picker, dashboard and transaction list."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QShowEvent
from PySide6.QtWidgets import (
    QButtonGroup,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from app.core.constants import INFLOW_TYPES, MOVEMENT_TYPES
from app.core.exceptions import PersonalPulseError
from app.schemas.finance import TransactionRead
from app.services.finance import FinanceServices
from app.ui.components.date_filter import DateFilter
from app.ui.components.toast import Toast
from app.ui.dialogs.add_expense import AddExpenseDialog
from app.ui.dialogs.add_income import AddIncomeDialog
from app.ui.dialogs.add_transfer import AddTransferDialog
from app.ui.dialogs.entry_dialog import EntryDialog
from app.ui.dialogs.opening_balances import OpeningBalancesDialog
from app.ui.pages.finance_dashboard import FinanceDashboard
from app.ui.pages.transaction_page import TransactionPage
from app.ui.theme_manager import ThemeManager


class FinancePage(QWidget):
    def __init__(self, title: str, services: FinanceServices, theme_manager: ThemeManager) -> None:
        super().__init__()
        self._services = services
        self.date_filter = DateFilter()
        self.dashboard = FinanceDashboard(services, theme_manager.theme.tokens)
        self.transactions = TransactionPage(services, self.date_filter.period())

        layout = QVBoxLayout(self)
        layout.setContentsMargins(32, 28, 24, 16)
        layout.setSpacing(12)
        header = QHBoxLayout()
        header.setSpacing(8)
        heading = QLabel(title)
        heading.setObjectName("pageTitle")
        header.addWidget(heading)
        header.addStretch(1)
        for text, keys, action in (
            ("Transfer", "Ctrl+T", self.add_transfer),
            ("Add income", "Ctrl+I", self.add_income),
            ("Add expense", "Ctrl+E", self.add_expense),
        ):
            button = QPushButton(text)
            button.setToolTip(f"{text} ({keys})")
            button.clicked.connect(action)
            if text == "Add expense":
                button.setObjectName("primary")
            header.addWidget(button)
        layout.addLayout(header)

        self.views = QStackedWidget()
        self._tabs = QButtonGroup(self)
        bar = QHBoxLayout()
        bar.setSpacing(0)
        views: tuple[tuple[str, QWidget], ...] = (
            ("Dashboard", self.dashboard),
            ("Transactions", self.transactions),
        )
        for index, (text, view) in enumerate(views):
            tab = QPushButton(text)
            tab.setObjectName("tab")
            tab.setCheckable(True)
            self._tabs.addButton(tab, index)
            self.views.addWidget(view)
            bar.addWidget(tab)
        bar.addStretch(1)
        bar.addWidget(self.date_filter)
        layout.addLayout(bar)
        layout.addWidget(self.views, stretch=1)
        self.toast = Toast(self)

        self._tabs.button(0).setChecked(True)
        self._tabs.idClicked.connect(self.show_view)
        self.date_filter.period_changed.connect(self.refresh)
        self.dashboard.opening_balances_requested.connect(self.edit_opening_balances)
        self.transactions.edit_requested.connect(self.edit_transaction)
        self.transactions.changed.connect(self._on_changed)
        self.toast.undo_requested.connect(self.undo)
        theme_manager.theme_changed.connect(
            lambda _name: self.dashboard.set_theme(theme_manager.theme.tokens)
        )

    # --- Showing ----------------------------------------------------------------------

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self.refresh()

    def show_view(self, index: int) -> None:
        self._tabs.button(index).setChecked(True)
        self.views.setCurrentIndex(index)
        self.refresh()

    def refresh(self) -> None:
        """Reload the view on screen. The other reloads when it is opened."""
        period = self.date_filter.period()
        if self.views.currentWidget() is self.dashboard:
            self.dashboard.refresh(period)
        else:
            self.transactions.refresh(period)

    def show_search(self) -> None:
        self.show_view(self.views.indexOf(self.transactions))
        self.transactions.focus_search()

    def _on_changed(self, message: str) -> None:
        self.refresh()
        self.toast.show_message(message, can_undo=True)

    # --- Adding and editing -----------------------------------------------------------

    def add_expense(self) -> EntryDialog:
        return self._open(AddExpenseDialog(self._services, parent=self))

    def add_income(self) -> EntryDialog:
        return self._open(AddIncomeDialog(self._services, parent=self))

    def add_transfer(self) -> EntryDialog:
        return self._open(AddTransferDialog(self._services, parent=self))

    def edit_transaction(self, transaction_id: int) -> EntryDialog | None:
        try:
            transaction = self._services.transactions.get(transaction_id)
        except PersonalPulseError as exc:
            self.refresh()
            self.toast.show_message(str(exc))
            return None
        return self._open(_dialog_for(transaction)(self._services, transaction, self))

    def _open(self, dialog: EntryDialog) -> EntryDialog:
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.saved.connect(self._on_changed)
        dialog.open()
        return dialog

    def edit_opening_balances(self) -> OpeningBalancesDialog:
        dialog = OpeningBalancesDialog(self._services, self)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.accepted.connect(self.refresh)
        dialog.accepted.connect(lambda: self.toast.show_message("Opening balances saved"))
        dialog.open()
        return dialog

    def undo(self) -> None:
        try:
            description = self._services.transactions.undo()
        except PersonalPulseError as exc:
            self.toast.show_message(str(exc))
            return
        self.refresh()
        self.toast.show_message(f"Undid {description}")


def _dialog_for(
    transaction: TransactionRead,
) -> type[AddExpenseDialog] | type[AddIncomeDialog] | type[AddTransferDialog]:
    if transaction.transaction_type in INFLOW_TYPES:
        return AddIncomeDialog
    if transaction.transaction_type in MOVEMENT_TYPES:
        return AddTransferDialog
    return AddExpenseDialog
