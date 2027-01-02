"""The Finance section: its header, period and month pickers, reminders and seven views."""

from __future__ import annotations

from datetime import date

from PySide6.QtCore import Qt
from PySide6.QtGui import QShowEvent
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from app.core.constants import INFLOW_TYPES, MOVEMENT_TYPES
from app.core.exceptions import PersonalPulseError
from app.schemas.finance import TransactionRead
from app.services.finance import FinanceServices
from app.ui.components.date_filter import DateFilter
from app.ui.components.month_picker import MonthPicker
from app.ui.components.toast import Toast
from app.ui.dialogs.add_expense import AddExpenseDialog
from app.ui.dialogs.add_income import AddIncomeDialog
from app.ui.dialogs.add_transfer import AddTransferDialog
from app.ui.dialogs.entry_dialog import EntryDialog
from app.ui.dialogs.opening_balances import OpeningBalancesDialog
from app.ui.labels import format_date
from app.ui.pages.budget_page import BudgetPage
from app.ui.pages.essential_needs_page import EssentialNeedsPage
from app.ui.pages.finance_dashboard import FinanceDashboard
from app.ui.pages.monthly_comparison_page import MonthlyComparisonPage
from app.ui.pages.savings_goals_page import SavingsGoalsPage
from app.ui.pages.transaction_page import TransactionPage
from app.ui.pages.waste_page import WastePage
from app.ui.theme_manager import ThemeManager


class FinancePage(QWidget):
    def __init__(self, title: str, services: FinanceServices, theme_manager: ThemeManager) -> None:
        super().__init__()
        self._services = services
        tokens = theme_manager.theme.tokens
        self.date_filter = DateFilter()
        self.month_picker = MonthPicker()
        self.dashboard = FinanceDashboard(services, tokens)
        self.transactions = TransactionPage(services, self.date_filter.period())
        self.essentials = EssentialNeedsPage(services, tokens)
        self.budget = BudgetPage(services, tokens)
        self.waste = WastePage(services, tokens)
        self.goals = SavingsGoalsPage(services, tokens)
        self.comparison = MonthlyComparisonPage(services, tokens)
        self._planning = (self.essentials, self.budget, self.waste, self.goals, self.comparison)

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
            ("Essentials", self.essentials),
            ("Budget", self.budget),
            ("Waste", self.waste),
            ("Goals", self.goals),
            ("Compare", self.comparison),
        )
        for index, (text, view) in enumerate(views):
            tab = QPushButton(text)
            tab.setObjectName("tab")
            tab.setCheckable(True)
            self._tabs.addButton(tab, index)
            self.views.addWidget(view)
            bar.addWidget(tab)
        bar.addStretch(1)
        layout.addLayout(bar)
        layout.addWidget(self._build_reminder())
        pickers = QHBoxLayout()
        pickers.addStretch(1)
        pickers.addWidget(self.date_filter)
        pickers.addWidget(self.month_picker)
        layout.addLayout(pickers)
        layout.addWidget(self.views, stretch=1)
        self.toast = Toast(self)

        self._tabs.button(0).setChecked(True)
        self._tabs.idClicked.connect(self.show_view)
        self.date_filter.period_changed.connect(self.refresh)
        self.month_picker.month_changed.connect(self.refresh)
        for page in self._planning:
            page.changed.connect(self._on_planning_changed)
            page.failed.connect(self._on_failed)
        self.waste.edit_requested.connect(self.edit_transaction)
        self.dashboard.opening_balances_requested.connect(self.edit_opening_balances)
        self.transactions.edit_requested.connect(self.edit_transaction)
        self.transactions.changed.connect(self._on_changed)
        self.toast.undo_requested.connect(self.undo)
        theme_manager.theme_changed.connect(lambda _name: self._set_theme(theme_manager))
        self._show_pickers()

    def _build_reminder(self) -> QFrame:
        self.reminder = QFrame()
        self.reminder.setObjectName("notice")
        layout = QHBoxLayout(self.reminder)
        layout.setContentsMargins(12, 6, 8, 6)
        self.reminder_text = QLabel()
        self.reminder_text.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.reminder_button = QPushButton("View")
        self.reminder_button.clicked.connect(self._show_due)
        layout.addWidget(self.reminder_text, stretch=1)
        layout.addWidget(self.reminder_button)
        self.reminder.hide()
        return self.reminder

    def _set_theme(self, theme_manager: ThemeManager) -> None:
        tokens = theme_manager.theme.tokens
        for page in (self.dashboard, *self._planning):
            page.set_theme(tokens)

    # --- Showing ----------------------------------------------------------------------

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self.refresh()

    def show_view(self, index: int) -> None:
        self._tabs.button(index).setChecked(True)
        self.views.setCurrentIndex(index)
        self._show_pickers()
        self.refresh()

    def refresh(self) -> None:
        """Reload the view on screen. The others reload when they are opened."""
        view = self.views.currentWidget()
        if view is self.essentials or view is self.budget:
            view.refresh(self.month_picker.month())
        elif view is self.goals or view is self.comparison:
            view.refresh()
        else:
            view.refresh(self.date_filter.period())
        self._show_reminder()

    def _show_pickers(self) -> None:
        view = self.views.currentWidget()
        self.month_picker.setVisible(view in (self.essentials, self.budget))
        self.date_filter.setVisible(view in (self.dashboard, self.transactions, self.waste))

    def _show_reminder(self) -> None:
        found = self._services.recurring.reminders()
        self.reminder.setVisible(bool(found))
        if not found:
            return
        overdue = sum(item.is_overdue for item in found)
        lines = [
            f"{item.name}: {'was due' if item.is_overdue else 'due'} {format_date(item.due_on)}"
            for item in found
        ]
        count = f"{len(found)} payment{'s' if len(found) != 1 else ''} to make"
        if overdue:
            count += f", {overdue} overdue"
        self.reminder_text.setText(f"{count}.  {'; '.join(lines[:3])}")
        self.reminder_text.setToolTip("\n".join(lines))
        self._first_due = found[0].due_on

    def _show_due(self) -> None:
        self.show_payments(self._first_due)

    def show_payments(self, month: date) -> None:
        """Open the essentials and commitments of the month containing ``month``."""
        self.month_picker.set_month(month)
        self.show_view(self.views.indexOf(self.essentials))

    def show_search(self) -> None:
        self.show_view(self.views.indexOf(self.transactions))
        self.transactions.focus_search()

    def _on_changed(self, message: str) -> None:
        self.refresh()
        self.toast.show_message(message, can_undo=True)

    def _on_planning_changed(self, message: str, can_undo: bool) -> None:
        self.refresh()
        self.toast.show_message(message, can_undo=can_undo)

    def _on_failed(self, message: str) -> None:
        self.refresh()
        self.toast.show_message(message)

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
