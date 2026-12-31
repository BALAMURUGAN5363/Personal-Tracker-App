"""Add or edit a savings goal, planned purchase or installment plan."""

from __future__ import annotations

from datetime import date

from PySide6.QtWidgets import QCheckBox, QHBoxLayout, QLineEdit, QWidget

from app.core.constants import FinancialGoalType
from app.core.date_utils import add_months
from app.schemas.common import validated
from app.schemas.planning import GoalInput, GoalRead
from app.services.finance import FinanceServices
from app.ui import labels
from app.ui.components.inputs import AmountEdit, ChoiceBox, DateEdit
from app.ui.dialogs.form_dialog import FormDialog, required_amount


class GoalDialog(FormDialog):
    def __init__(
        self,
        services: FinanceServices,
        goal: GoalRead | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__("Edit goal" if goal else "Add goal", parent)
        self._services = services
        self._goal = goal
        self.name = QLineEdit()
        self.name.setMaxLength(120)
        self.kind = ChoiceBox(labels.options(labels.GOAL_TYPE))
        self.target = AmountEdit()
        self.initial = AmountEdit()
        self.monthly = AmountEdit("Optional")
        self.start = DateEdit(date.today().replace(day=1))
        self.has_target_date = QCheckBox("Finish by")
        self.target_date = DateEdit(add_months(date.today(), 6))
        self.target_date.setEnabled(False)
        self.has_target_date.toggled.connect(self.target_date.setEnabled)
        finishing = QHBoxLayout()
        finishing.addWidget(self.has_target_date)
        finishing.addWidget(self.target_date, stretch=1)
        self.status = ChoiceBox(labels.options(labels.GOAL_STATUS))
        self.notes = QLineEdit()
        self.form.addRow("Name", self.name)
        self.form.addRow("Kind", self.kind)
        self.form.addRow("Total amount (₹)", self.target)
        self.form.addRow("Already paid or saved (₹)", self.initial)
        self.form.addRow("Planned each month (₹)", self.monthly)
        self.form.addRow("Started on", self.start)
        self.form.addRow("", finishing)
        self.form.addRow("Status", self.status)
        self.form.addRow("Notes", self.notes)
        self.form.setRowVisible(self.status, goal is not None)
        self.kind.set_value(FinancialGoalType.SAVINGS)
        if goal is not None:
            self._load(goal)

    def _load(self, goal: GoalRead) -> None:
        self.name.setText(goal.name)
        self.kind.set_value(goal.goal_type)
        self.target.set_minor(goal.target_amount_minor)
        self.initial.set_minor(goal.initial_amount_minor)
        if goal.monthly_contribution_minor is not None:
            self.monthly.set_minor(goal.monthly_contribution_minor)
        self.start.set_day(goal.start_date)
        self.has_target_date.setChecked(goal.target_date is not None)
        if goal.target_date is not None:
            self.target_date.set_day(goal.target_date)
        self.status.set_value(goal.status)
        self.notes.setText(goal.notes or "")

    def _submit(self) -> tuple[str, bool]:
        data = validated(
            GoalInput,
            name=self.name.text(),
            goal_type=self.kind.value(),
            target_amount_minor=required_amount(self.target, "Enter the total amount"),
            initial_amount_minor=self.initial.minor() or 0,
            monthly_contribution_minor=self.monthly.minor(),
            start_date=self.start.day(),
            target_date=self.target_date.day() if self.has_target_date.isChecked() else None,
            status=self.status.value(),
            notes=self.notes.text(),
        )
        if self._goal is None:
            self._services.savings.create(data)
            return f"Added “{data.name}”", False
        self._services.savings.update(self._goal.id, data)
        return f"Updated “{data.name}”", False
