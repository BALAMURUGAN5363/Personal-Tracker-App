"""Add or edit a habit."""

from __future__ import annotations

from PySide6.QtWidgets import QLineEdit, QWidget

from app.core.constants import GoalPeriod
from app.schemas.common import validated
from app.schemas.health import HABIT_LIMITS, HabitInput, HabitRead
from app.services.health import HealthServices
from app.ui import labels
from app.ui.components.inputs import ChoiceBox, DateEdit
from app.ui.dialogs.form_dialog import FormDialog


class HabitDialog(FormDialog):
    def __init__(
        self,
        services: HealthServices,
        habit: HabitRead | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__("Edit habit" if habit else "Add habit", parent)
        self._services = services
        self._habit = habit
        self.name = QLineEdit()
        self.name.setMaxLength(80)
        self.period = ChoiceBox(labels.options(labels.GOAL_PERIOD))
        self.target = ChoiceBox()
        self.start = DateEdit()
        self.description = QLineEdit()
        self.description.setPlaceholderText("Optional")
        self.form.addRow("Name", self.name)
        self.form.addRow("How often", self.period)
        self.form.addRow("Days to do it", self.target)
        self.form.addRow("Starts on", self.start)
        self.form.addRow("Description", self.description)
        self.period.currentIndexChanged.connect(self._show_target)
        if habit is not None:
            self.name.setText(habit.name)
            self.period.set_value(habit.period)
            self.start.set_day(habit.start_date)
            self.description.setText(habit.description or "")
        self._show_target()
        if habit is not None:
            self.target.set_value(habit.target_count)

    def _show_target(self) -> None:
        period = self.period.value()
        self.target.set_options(
            [(labels.count(n, "day"), n) for n in range(1, HABIT_LIMITS[period] + 1)]
        )
        self.form.setRowVisible(self.target, period is not GoalPeriod.DAILY)

    def _submit(self) -> tuple[str, bool]:
        data = validated(
            HabitInput,
            name=self.name.text(),
            period=self.period.value(),
            target_count=self.target.value(),
            start_date=self.start.day(),
            description=self.description.text(),
        )
        if self._habit is None:
            self._services.habits.create(data)
            return f"Added “{data.name}”", False
        self._services.habits.update(self._habit.id, data)
        return f"Updated “{data.name}”", False
