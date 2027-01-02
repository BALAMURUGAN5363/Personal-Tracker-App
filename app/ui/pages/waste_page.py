"""Confirmed and suspected waste, and what stopping it would save."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QGridLayout, QLabel

from app.core.date_utils import DateRange
from app.core.money_utils import format_inr, format_percent
from app.schemas.planning import WasteItem, WasteReport
from app.services.finance import FinanceServices
from app.ui import labels
from app.ui.components.record_table import RecordTable, TableColumn
from app.ui.components.summary_card import set_tone
from app.ui.pages.finance_dashboard import clear_grid
from app.ui.pages.planning_page import PlanningPage, action_row, button
from app.ui.styles.tokens import Tokens


def _reasons(item: WasteItem) -> str:
    if item.is_confirmed:
        return "You marked this unwanted"
    return "; ".join(flag.reason for flag in item.flags)


def _rules(item: WasteItem) -> str:
    if item.is_confirmed:
        return "Confirmed"
    return f"Suspected: {', '.join(labels.WASTE_RULE[flag.rule] for flag in item.flags)}"


class WastePage(PlanningPage[FinanceServices]):
    edit_requested = Signal(int)

    def __init__(self, services: FinanceServices, tokens: Tokens) -> None:
        super().__init__(services, tokens)
        self._period: DateRange | None = None
        self.data: WasteReport | None = None
        self.cards = self._add_cards(
            {
                "confirmed": "Confirmed waste",
                "of_expenses": "Waste share of expenses",
                "monthly": "Avoidable every month",
                "suspected": "Suspected waste",
                "of_income": "Waste share of income",
                "annual": "Projected over a year",
            }
        )
        top = self._add_section("Top 5 avoidable expenses")
        self.top = QGridLayout()
        self.top.setHorizontalSpacing(16)
        self.top.setVerticalSpacing(8)
        self.top.setColumnStretch(0, 1)
        top.addLayout(self.top)

        layout = self._add_section("What to look at")
        self.table: RecordTable[WasteItem] = RecordTable(
            [
                TableColumn("Description", 150, lambda i: i.merchant or i.title),
                TableColumn("Date", 115, lambda i: labels.format_date(i.transaction_date)),
                TableColumn("Amount", 110, lambda i: format_inr(i.amount_minor), is_amount=True),
                TableColumn("Avoidable", 110, lambda i: format_inr(i.wasted_minor), is_amount=True),
                TableColumn(
                    "Status", 165, _rules, tone=lambda i: "bad" if i.is_confirmed else "warn"
                ),
                TableColumn("Why", 220, _reasons),
            ],
            "Nothing looks wasteful in this period",
            multiple=True,
        )
        self.table.tones = tokens.tones
        layout.addWidget(self.table)
        self.unwanted_button = button("Mark unwanted", self.mark_unwanted)
        self.justified_button = button("Mark justified", self.mark_justified)
        self.edit_button = button("Edit", self._edit)
        layout.addLayout(
            action_row(
                self._hint(
                    "Suspected items are only hints. Marking one unwanted confirms it, and "
                    "marking it justified clears it."
                ),
                (self.unwanted_button, self.justified_button, self.edit_button),
            )
        )
        self.table.selection_changed.connect(self._show_actions)
        self.table.activated_row.connect(self._edit)
        self.content.addStretch(1)
        self._show_actions()

    def set_theme(self, tokens: Tokens) -> None:
        super().set_theme(tokens)
        self.table.tones = tokens.tones
        if self._period is not None:
            self.refresh(self._period)

    def refresh(self, period: DateRange) -> None:
        self._period = period
        self.data = data = self._services.waste.analyse(period)
        count = sum(item.is_confirmed for item in data.items)
        for key, amount, number in (
            ("confirmed", data.confirmed_minor, count),
            ("suspected", data.suspected_minor, len(data.items) - count),
        ):
            self.cards[key].show_value(
                format_inr(amount), f"{number} expense{'s' if number != 1 else ''}"
            )
        self.cards["of_expenses"].show_value(
            format_percent(data.confirmed_of_expenses),
            f"Confirmed. Suspected: {format_percent(data.suspected_of_expenses)}",
        )
        self.cards["of_income"].show_value(
            format_percent(data.confirmed_of_income),
            f"Confirmed. Suspected: {format_percent(data.suspected_of_income)}",
        )
        self.cards["monthly"].show_value(
            format_inr(data.avoidable_monthly_minor), "Repeating charges you could stop"
        )
        self.cards["annual"].show_value(
            format_inr(data.projected_annual_minor), "Estimate: monthly amount × 12"
        )
        self._show_top(data)
        self.table.set_records(data.items, lambda item: item.transaction_id)

    def _show_top(self, data: WasteReport) -> None:
        clear_grid(self.top)
        if not data.top:
            self.top.addWidget(self._hint("Nothing avoidable found in this period"), 0, 0)
        for row, entry in enumerate(data.top):
            name = entry.name if entry.count == 1 else f"{entry.name} ({entry.count} times)"
            state = QLabel("Confirmed" if entry.is_confirmed else "Suspected")
            self.top.addWidget(QLabel(name), row, 0)
            self.top.addWidget(state, row, 1)
            amount = QLabel(format_inr(entry.amount_minor))
            amount.setAlignment(Qt.AlignmentFlag.AlignRight)
            self.top.addWidget(amount, row, 2)
            set_tone(state, "bad" if entry.is_confirmed else "warn")

    def _show_actions(self) -> None:
        chosen = self.table.selected()
        self.unwanted_button.setEnabled(any(not item.is_confirmed for item in chosen))
        self.justified_button.setEnabled(bool(chosen))
        self.edit_button.setEnabled(len(chosen) == 1)

    def mark_unwanted(self) -> None:
        ids = [item.transaction_id for item in self.table.selected()]
        text = f"Marked {len(ids)} as unwanted"
        self._run(lambda: self._services.waste.mark_unwanted(ids), text, can_undo=True)

    def mark_justified(self) -> None:
        ids = [item.transaction_id for item in self.table.selected()]
        text = f"Marked {len(ids)} as justified"
        self._run(lambda: self._services.waste.mark_justified(ids), text, can_undo=True)

    def _edit(self) -> None:
        if item := self.table.current():
            self.edit_requested.emit(item.transaction_id)
