"""Savings goals, planned purchases and installment plans, with their progress."""

from __future__ import annotations

from datetime import date, timedelta

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QVBoxLayout,
    QWidget,
)

from app import labels
from app.core.constants import FinancialGoalType, GoalStatus
from app.core.date_utils import DateRange
from app.core.money_utils import format_inr, format_percent
from app.schemas.planning import ContributionRead, GoalRead
from app.services.finance import FinanceServices
from app.ui.components.record_table import RecordTable, TableColumn
from app.ui.components.summary_card import set_tone
from app.ui.dialogs.form_dialog import FormDialog
from app.ui.dialogs.goal_dialog import GoalDialog
from app.ui.dialogs.payment_dialog import PaymentDialog, PaymentMode, PaymentSetup
from app.ui.pages.planning_page import PlanningPage, button
from app.ui.styles.tokens import Tokens

# How far back to look for a payment that may belong to a goal.
MATCH_DAYS = 120


def goal_state(goal: GoalRead) -> tuple[str, str]:
    """The state in words, and the tone that goes with it."""
    if goal.is_complete:
        return "Complete", "good"
    if goal.status is not GoalStatus.ACTIVE:
        return labels.GOAL_STATUS[goal.status], ""
    if goal.is_late:
        return "Past its date", "bad"
    if goal.is_on_track is None:
        return "In progress", "info"
    return ("On track", "good") if goal.is_on_track else ("Behind plan", "warn")


class GoalCard(QFrame):
    """One goal: progress, what is left and what it takes to finish."""

    def __init__(self, goal: GoalRead, page: SavingsGoalsPage) -> None:
        super().__init__()
        self.goal = goal
        self.setObjectName("card")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(8)
        header = QHBoxLayout()
        name = QLabel(goal.name)
        name.setObjectName("sectionTitle")
        kind = QLabel(labels.GOAL_TYPE[goal.goal_type])
        kind.setObjectName("hint")
        text, tone = goal_state(goal)
        self.state = QLabel(text)
        set_tone(self.state, tone)
        for widget in (name, kind):
            header.addWidget(widget)
        header.addStretch(1)
        header.addWidget(self.state)
        layout.addLayout(header)

        progress = QHBoxLayout()
        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.bar.setTextVisible(False)
        percent = goal.progress_percent or 0
        self.bar.setValue(int(min(max(percent, 0), 100)))
        self.bar.setAccessibleName(f"{goal.name}: {format_percent(goal.progress_percent)}")
        self.percent = QLabel(format_percent(goal.progress_percent))
        self.percent.setObjectName("strong")
        progress.addWidget(self.bar, stretch=1)
        progress.addWidget(self.percent)
        layout.addLayout(progress)

        figures = QGridLayout()
        figures.setHorizontalSpacing(16)
        figures.setVerticalSpacing(2)
        paid = "Paid" if goal.goal_type is FinancialGoalType.INSTALLMENT else "Saved"
        self.figures = {
            paid: f"{format_inr(goal.saved_minor)} of {format_inr(goal.target_amount_minor)}",
            "Remaining": format_inr(goal.remaining_minor),
            "Needed each month": _needed(goal),
            "Planned each month": _planned(goal),
        }
        for column, (heading, value) in enumerate(self.figures.items()):
            title = QLabel(heading)
            title.setObjectName("hint")
            figures.addWidget(title, 0, column)
            figure = QLabel(value)
            figure.setWordWrap(True)
            figures.addWidget(figure, 1, column, Qt.AlignmentFlag.AlignTop)
            figures.setColumnStretch(column, 1)
        layout.addLayout(figures)

        actions = QHBoxLayout()
        actions.setSpacing(6)
        self.history_button = button("Show history", self._toggle_history)
        self.history_button.setEnabled(bool(goal.contributions))
        self.add_button = button("Add payment…", lambda: page.open_contribution(goal))
        actions.addWidget(self.history_button)
        actions.addStretch(1)
        actions.addWidget(self.add_button)
        actions.addWidget(button("Edit", lambda: page.edit_goal(goal)))
        actions.addWidget(button("Delete", lambda: page.delete_goal(goal)))
        layout.addLayout(actions)

        self.history = QWidget()
        history = QVBoxLayout(self.history)
        history.setContentsMargins(0, 0, 0, 0)
        self.table: RecordTable[ContributionRead] = RecordTable(
            [
                TableColumn("Date", 120, lambda c: labels.format_date(c.contribution_date)),
                TableColumn("Amount", 130, lambda c: format_inr(c.amount_minor), is_amount=True),
                TableColumn(
                    "Kind",
                    170,
                    lambda c: "From a transaction" if c.transaction_id else "Progress only",
                ),
            ],
            "Nothing added yet",
            max_rows=6,
        )
        self.table.set_records(goal.contributions, lambda c: c.id)
        self.remove_button = button("Remove from goal", lambda: page.remove(self.table.current()))
        self.remove_button.setEnabled(False)
        self.table.selection_changed.connect(
            lambda: self.remove_button.setEnabled(self.table.current() is not None)
        )
        history.addWidget(self.table)
        remove = QHBoxLayout()
        remove.addStretch(1)
        remove.addWidget(self.remove_button)
        history.addLayout(remove)
        self.history.hide()
        layout.addWidget(self.history)

    def _toggle_history(self) -> None:
        self.show_history(self.history.isHidden())

    def show_history(self, shown: bool) -> None:
        self.history.setVisible(shown)
        self.history_button.setText("Hide history" if shown else "Show history")


class SavingsGoalsPage(PlanningPage[FinanceServices]):
    def __init__(self, services: FinanceServices, tokens: Tokens) -> None:
        super().__init__(services, tokens)
        self.summary = self._add_cards(
            {
                "saved": "Put aside so far",
                "remaining": "Still to go",
                "monthly": "Needed each month",
            }
        )
        header = QHBoxLayout()
        self.note = self._hint()
        self.add_button = button("Add goal", self.new_goal, primary=True)
        header.addWidget(self.note, stretch=1)
        header.addWidget(self.add_button)
        self.content.addLayout(header)
        self._list = QVBoxLayout()
        self._list.setSpacing(12)
        self.content.addLayout(self._list)
        self.content.addStretch(1)
        self.goal_cards: list[GoalCard] = []

    def refresh(self) -> None:
        goals = self._services.savings.goals()
        opened = {card.goal.id for card in self.goal_cards if not card.history.isHidden()}
        for card in self.goal_cards:
            self._list.removeWidget(card)
            card.hide()
            card.deleteLater()
        self.goal_cards = [GoalCard(goal, self) for goal in goals]
        for card in self.goal_cards:
            self._list.addWidget(card)
            card.show_history(card.goal.id in opened and bool(card.goal.contributions))
        active = [g for g in goals if g.status is GoalStatus.ACTIVE]
        self.summary["saved"].show_value(
            format_inr(sum(g.saved_minor for g in active)), "Across active goals"
        )
        self.summary["remaining"].show_value(
            format_inr(sum(g.remaining_minor for g in active)), "Across active goals"
        )
        dated = [g.required_monthly_minor for g in active if g.required_monthly_minor is not None]
        self.summary["monthly"].show_value(
            format_inr(sum(dated)) if dated else "N/A", "For goals with a finish date"
        )
        self.note.setText(
            "" if goals else "Add a goal, a planned purchase or a course paid in installments."
        )

    def new_goal(self) -> GoalDialog:
        return self._open(GoalDialog(self._services, parent=self))

    def edit_goal(self, goal: GoalRead) -> GoalDialog:
        return self._open(GoalDialog(self._services, goal, self))

    def delete_goal(self, goal: GoalRead) -> None:
        self._delete(self._services.savings.delete, goal.id, goal.name)

    def remove(self, contribution: ContributionRead | None) -> None:
        if contribution is None:
            return
        remove = self._services.savings.remove_contribution
        if contribution.transaction_id is None:
            self._delete(remove, contribution.id, format_inr(contribution.amount_minor))
        else:
            self._run(lambda: remove(contribution.id), "Removed from the goal", can_undo=True)

    def open_contribution(self, goal: GoalRead) -> FormDialog:
        service, today = self._services.savings, date.today()
        amount = min(goal.monthly_contribution_minor or 0, goal.remaining_minor)
        saving = goal.goal_type is FinancialGoalType.SAVINGS
        setup = PaymentSetup(
            name=goal.name,
            amount_minor=amount,
            day=today,
            candidates=self._services.transactions.payment_candidates(
                "goal_id",
                DateRange(today - timedelta(days=MATCH_DAYS), today),
                name=goal.name,
                amount_minor=amount,
            ),
            record=lambda payment: service.pay(
                goal.id,
                amount_minor=payment.amount_minor,
                paid_on=payment.day,
                account_id=payment.account_id,
                envelope_id=payment.envelope_id,
            ),
            link=lambda transaction_id: service.link(goal.id, transaction_id),
            note=lambda paid, day: service.contribute(goal.id, paid, day),
            withdraw=lambda taken, day: service.withdraw(goal.id, taken, day),
            # Money saved is still the user's, so by default it is not an expense.
            first_mode=PaymentMode.NOTE if saving else PaymentMode.RECORD,
            hint="This is added to your transactions as an expense.",
        )
        return self._open(PaymentDialog(setup, self._services.transactions.accounts(), self))


def _needed(goal: GoalRead) -> str:
    if goal.is_complete:
        return "Nothing"
    if goal.required_monthly_minor is None or goal.target_date is None:
        return "N/A (no finish date)"
    return f"{format_inr(goal.required_monthly_minor)} until {goal.target_date:%b %Y}"


def _planned(goal: GoalRead) -> str:
    if not goal.monthly_contribution_minor:
        return "Not set"
    text = format_inr(goal.monthly_contribution_minor)
    if goal.payments_left:
        text += f", {goal.payments_left} left"
    if goal.finishes_in is not None:
        text += f" (to {goal.finishes_in:%b %Y})"
    return text
