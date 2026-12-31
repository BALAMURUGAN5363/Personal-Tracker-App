"""Headline figures, charts and account balances for one period."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QResizeEvent
from PySide6.QtWidgets import (
    QBoxLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from app.core.constants import AccountType
from app.core.date_utils import DateRange
from app.core.money_utils import format_inr, format_percent
from app.schemas.finance import AccountBalance, DashboardData, EnvelopeBalance
from app.services.finance import FinanceServices
from app.ui.components.chart_widget import BarListChart, IncomeExpenseChart, SpendingTrendChart
from app.ui.components.summary_card import SummaryCard, set_negative
from app.ui.labels import format_date
from app.ui.styles.tokens import Tokens

CARD_COLUMNS = 3
# Below this width the charts and tables stack in one column.
TWO_COLUMN_WIDTH = 860
_RIGHT = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter


class FinanceDashboard(QWidget):
    opening_balances_requested = Signal()

    def __init__(self, services: FinanceServices, tokens: Tokens) -> None:
        super().__init__()
        self._services = services
        self.data: DashboardData | None = None

        self.cards = {
            key: SummaryCard(title)
            for key, title in (
                ("income", "Total income"),
                ("expenditure", "Expenditure"),
                ("savings", "Savings"),
                ("essential", "Essential"),
                ("non_essential", "Non-essential"),
                ("unwanted", "Unwanted"),
                ("savings_rate", "Savings rate"),
                ("available", "Available balance"),
                ("total", "Total balance in 3 accounts"),
            )
        }
        cards = QGridLayout()
        cards.setSpacing(12)
        for index, card in enumerate(self.cards.values()):
            cards.addWidget(card, index // CARD_COLUMNS, index % CARD_COLUMNS)

        self.income_expenses = IncomeExpenseChart(tokens)
        self.necessity = BarListChart(
            "Essential vs non-essential", "No spending in this period", tokens
        )
        self.trend = SpendingTrendChart(tokens)
        self.categories = BarListChart("Spending by category", "No spending in this period", tokens)
        self._charts = (self.income_expenses, self.necessity, self.trend, self.categories)
        self._chart_grid = QGridLayout()
        self._chart_grid.setSpacing(12)
        for index, chart in enumerate(self._charts):
            self._chart_grid.addWidget(chart, index, 0)

        self.accounts_card, accounts_layout = self._section("Accounts")
        self.accounts_grid = QGridLayout()
        self.accounts_grid.setHorizontalSpacing(24)
        self.accounts_grid.setVerticalSpacing(6)
        self.accounts_grid.setColumnStretch(0, 1)
        accounts_layout.addLayout(self.accounts_grid)
        footer = QHBoxLayout()
        self.opening_button = QPushButton("Set opening balances…")
        self.opening_button.clicked.connect(self.opening_balances_requested)
        footer.addWidget(self.opening_button)
        footer.addStretch(1)
        accounts_layout.addLayout(footer)

        self.credits_card, credits_layout = self._section("Money in")
        self.credits_grid = QGridLayout()
        self.credits_grid.setVerticalSpacing(6)
        self.credits_grid.setColumnStretch(0, 1)
        credits_layout.addLayout(self.credits_grid)
        credits_layout.addStretch(1)

        self._lower = lower = QHBoxLayout()
        lower.setSpacing(12)
        lower.addWidget(self.accounts_card, stretch=3)
        lower.addWidget(self.credits_card, stretch=2)

        content = QWidget()
        content.setObjectName("scrollContent")
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 8, 8)
        layout.setSpacing(12)
        layout.addLayout(cards)
        layout.addLayout(self._chart_grid)
        layout.addLayout(lower)
        layout.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.viewport().setAutoFillBackground(False)
        scroll.setWidget(content)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(scroll)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        columns = 2 if self.width() >= TWO_COLUMN_WIDTH else 1
        for index, chart in enumerate(self._charts):
            self._chart_grid.addWidget(chart, index // columns, index % columns)
        self._chart_grid.setColumnStretch(0, 1)
        self._chart_grid.setColumnStretch(1, columns - 1)
        direction = QBoxLayout.Direction
        self._lower.setDirection(direction.LeftToRight if columns == 2 else direction.TopToBottom)

    @staticmethod
    def _section(title: str) -> tuple[QFrame, QVBoxLayout]:
        card = QFrame()
        card.setObjectName("card")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(10)
        heading = QLabel(title)
        heading.setObjectName("sectionTitle")
        layout.addWidget(heading)
        return card, layout

    def set_theme(self, tokens: Tokens) -> None:
        for chart in self._charts:
            chart.set_theme(tokens)

    def refresh(self, period: DateRange) -> None:
        self.data = data = self._services.cashflow.dashboard(period)
        self._show_cards(data, period)
        self.income_expenses.set_points(data.monthly)
        self.trend.set_points(data.trend, daily=data.trend_is_daily)
        summary = data.summary
        self.necessity.set_rows(
            [
                ("Essential", summary.essential_minor),
                ("Non-essential", summary.non_essential_minor),
                ("Unclassified", summary.unclassified_minor),
            ]
        )
        self.categories.set_rows([(c.name, c.amount_minor) for c in data.categories])
        self._show_accounts(data)
        self._show_credits(data)

    def _show_cards(self, data: DashboardData, period: DateRange) -> None:
        summary = data.summary
        as_of = f"On {format_date(period.end)}"

        def of_spending(share: str) -> str:
            return "No spending yet" if share == "N/A" else f"{share} of expenditure"

        def money(key: str, amount: int, caption: str) -> None:
            self.cards[key].show_value(format_inr(amount), caption, negative=amount < 0)

        refunds = summary.refunds_minor
        money("income", summary.income_minor, "Earned income only")
        money(
            "expenditure",
            summary.expenditure_minor,
            f"{format_inr(refunds)} refunds not deducted" if refunds else "Transfers excluded",
        )
        money("savings", summary.savings_minor, "Income less expenditure")
        money(
            "essential",
            summary.essential_minor,
            of_spending(format_percent(summary.essential_share)),
        )
        money(
            "non_essential",
            summary.non_essential_minor,
            of_spending(format_percent(summary.non_essential_share)),
        )
        money(
            "unwanted", summary.unwanted_minor, of_spending(format_percent(summary.unwanted_share))
        )
        rate = summary.savings_rate
        self.cards["savings_rate"].show_value(
            format_percent(rate),
            "No income in this period" if rate is None else "Savings as a share of income",
            negative=rate is not None and rate < 0,
        )
        money("available", summary.available_balance_minor, f"{as_of}, less card dues")
        money("total", summary.total_balance_minor, as_of)

    def _show_accounts(self, data: DashboardData) -> None:
        clear_grid(self.accounts_grid)
        for column, heading in enumerate(("", "Opening", "In", "Out", "Closing")):
            label = QLabel(heading)
            label.setObjectName("hint")
            label.setAlignment(_RIGHT)
            self.accounts_grid.addWidget(label, 0, column)
        row = 1
        in_total = [a for a in data.balances.accounts if a.include_in_total]
        others = [a for a in data.balances.accounts if not a.include_in_total]
        for account in in_total:
            row = self._add_account(account, row)
        self._add_total(f"Total in {len(in_total)} accounts", data.balances.total_minor, row)
        row += 1
        for account in others:
            row = self._add_account(account, row)

    def _add_account(self, account: AccountBalance, row: int) -> int:
        name = account.name
        if account.account_type is AccountType.CREDIT_CARD and account.closing_minor < 0:
            name += " (owed)"
        self._add_balance_row(name, account, row, strong=bool(account.envelopes))
        row += 1
        for envelope in account.envelopes:
            values = (envelope.opening_minor, envelope.credit_minor, envelope.debit_minor)
            if envelope.envelope_id is None and not any(values):
                continue
            self._add_balance_row(f"    {envelope.name}", envelope, row)
            row += 1
        return row

    def _add_balance_row(
        self,
        name: str,
        balance: AccountBalance | EnvelopeBalance,
        row: int,
        *,
        strong: bool = False,
    ) -> None:
        texts = [name]
        amounts = (
            balance.opening_minor,
            balance.credit_minor,
            balance.debit_minor,
            balance.closing_minor,
        )
        texts += [format_inr(amount) for amount in amounts]
        for column, text in enumerate(texts):
            label = QLabel(text)
            if strong:
                label.setObjectName("strong")
            if column:
                label.setAlignment(_RIGHT)
                set_negative(label, amounts[column - 1] < 0)
            self.accounts_grid.addWidget(label, row, column)

    def _add_total(self, name: str, amount: int, row: int) -> None:
        for column, text in ((0, name), (4, format_inr(amount))):
            label = QLabel(text)
            label.setObjectName("strong")
            if column:
                label.setAlignment(_RIGHT)
                set_negative(label, amount < 0)
            self.accounts_grid.addWidget(label, row, column)

    def _show_credits(self, data: DashboardData) -> None:
        clear_grid(self.credits_grid)
        income = data.income
        rows: list[tuple[str, int | None]] = [
            ("Counted as income", None),
            ("Salary", income.salary_minor),
            ("Bonus", income.bonus_minor),
            ("Other income", income.other_minor),
            ("Not counted as income", None),
            ("Refunds", income.refunds_minor),
            ("Reimbursements", income.reimbursements_minor),
            ("Allowances", income.allowances_minor),
            ("Balance brought forward", income.last_month_balance_minor),
        ]
        for row, (name, amount) in enumerate(rows):
            label = QLabel(name)
            self.credits_grid.addWidget(label, row, 0)
            if amount is None:
                label.setObjectName("hint")
                continue
            value = QLabel(format_inr(amount))
            value.setAlignment(_RIGHT)
            set_negative(value, amount < 0)
            self.credits_grid.addWidget(value, row, 1)


def clear_grid(grid: QGridLayout) -> None:
    while (item := grid.takeAt(0)) is not None:
        widget = item.widget()
        if widget is not None:
            widget.hide()
            widget.deleteLater()
