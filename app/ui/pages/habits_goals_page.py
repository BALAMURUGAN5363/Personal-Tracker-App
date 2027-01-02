"""Habits to tick off and health goals, with their streaks."""

from __future__ import annotations

from datetime import date

from PySide6.QtCore import QDate
from PySide6.QtWidgets import QHBoxLayout, QLabel

from app.core.constants import GoalPeriod, HealthGoalType
from app.core.money_utils import format_percent
from app.schemas.health import HabitRead, HealthGoalRead
from app.services.health import HealthServices
from app.ui import labels
from app.ui.components.inputs import DateEdit
from app.ui.components.record_table import RecordTable, TableColumn
from app.ui.dialogs.habit_dialog import HabitDialog
from app.ui.dialogs.health_goal_dialog import HealthGoalDialog
from app.ui.pages.planning_page import PlanningPage, button
from app.ui.styles.tokens import Tokens


def _often(habit: HabitRead) -> str:
    if habit.period is GoalPeriod.DAILY:
        return "Every day"
    days = labels.count(habit.target_count, "day")
    return f"{days} a {labels.PERIOD_UNIT[habit.period]}"


def _streak(number: int, period: GoalPeriod) -> str:
    return labels.count(number, labels.PERIOD_UNIT[period])


def _actual(goal: HealthGoalRead) -> str:
    if goal.current is None:
        return "Not under way"
    if goal.goal_type is HealthGoalType.BOOLEAN or goal.current.actual is None:
        return labels.HEALTH_GOAL_STATE[goal.current.state]
    return (
        f"{labels.with_unit(goal.current.actual, goal.metric.unit)}"
        f" · {labels.HEALTH_GOAL_STATE[goal.current.state]}"
    )


def _met(goal: HealthGoalRead) -> str:
    if not goal.counted:
        return "N/A"
    share = format_percent(goal.success_percent)
    return f"{goal.met_count} of {goal.counted} ({share})"


class HabitsGoalsPage(PlanningPage[HealthServices]):
    def __init__(self, services: HealthServices, tokens: Tokens) -> None:
        super().__init__(services, tokens)
        self._build_habits()
        self._build_goals(tokens)
        self.content.addStretch(1)
        self._show_actions()

    def _build_habits(self) -> None:
        section = self._add_section("Habits", button("Add habit", self.new_habit))
        picker = QHBoxLayout()
        self.day = DateEdit()
        self.day.setAccessibleName("Day to tick habits for")
        self.day.dateChanged.connect(lambda _day: self.refresh())
        picker.addWidget(QLabel("For"))
        picker.addWidget(self.day)
        picker.addStretch(1)
        section.addLayout(picker)
        self.habits: RecordTable[HabitRead] = RecordTable(
            [
                TableColumn("Habit", 180, lambda h: h.name),
                TableColumn(
                    "Done",
                    80,
                    lambda h: "✓ Yes" if h.is_done else "No",
                    tone=lambda h: "good" if h.is_done else None,
                ),
                TableColumn("How often", 130, _often),
                TableColumn(
                    "This period",
                    110,
                    lambda h: f"{h.done_in_period} of {h.target_count}",
                ),
                TableColumn("Current streak", 130, lambda h: _streak(h.streak.current, h.period)),
                TableColumn("Longest", 110, lambda h: _streak(h.streak.longest, h.period)),
                TableColumn("Status", 80, lambda h: "Active" if h.is_active else "Paused"),
            ],
            "Add something you want to do regularly, such as stretching or reading.",
        )
        section.addWidget(self.habits)
        actions = QHBoxLayout()
        self.done_button = button("Mark done", self.toggle_done)
        self.pause_habit_button = button("Pause", self.toggle_habit)
        self.edit_habit_button = button("Edit", self.edit_habit)
        self.delete_habit_button = button("Delete", self.delete_habit)
        actions.addWidget(self.done_button)
        actions.addStretch(1)
        for item in (self.pause_habit_button, self.edit_habit_button, self.delete_habit_button):
            actions.addWidget(item)
        section.addLayout(actions)
        self.habits.selection_changed.connect(self._show_actions)
        self.habits.activated_row.connect(self.toggle_done)

    def _build_goals(self, tokens: Tokens) -> None:
        section = self._add_section("Health goals", button("Add goal", self.new_goal))
        self.goals: RecordTable[HealthGoalRead] = RecordTable(
            [
                TableColumn("Goal", 200, lambda g: g.name),
                TableColumn(
                    "Target",
                    175,
                    lambda g: labels.goal_target(
                        g.goal_type, g.target_min, g.target_max, g.metric.unit
                    ),
                ),
                TableColumn("How often", 110, lambda g: labels.GOAL_PERIOD[g.period]),
                TableColumn(
                    "Now",
                    175,
                    _actual,
                    tone=lambda g: g.current and labels.HEALTH_GOAL_TONE.get(g.current.state),
                ),
                TableColumn("Met so far", 135, _met),
                TableColumn("Streak", 85, lambda g: _streak(g.streak.current, g.period)),
                TableColumn("Status", 75, lambda g: "Active" if g.is_active else "Paused"),
            ],
            "Add a target, such as 8,000 steps a day or 150 workout minutes a week.",
        )
        section.addWidget(self.goals)
        actions = QHBoxLayout()
        actions.addWidget(
            self._hint(
                "Only days, weeks and months with something logged count as met or missed."
                " Changing a target leaves the finished ones as they were."
            ),
            stretch=1,
        )
        self.pause_goal_button = button("Pause", self.toggle_goal)
        self.edit_goal_button = button("Edit", self.edit_goal)
        self.delete_goal_button = button("Delete", self.delete_goal)
        for item in (self.pause_goal_button, self.edit_goal_button, self.delete_goal_button):
            actions.addWidget(item)
        section.addLayout(actions)
        self.goals.selection_changed.connect(self._show_actions)
        self.goals.activated_row.connect(self.edit_goal)
        self.goals.tones = self.habits.tones = tokens.tones

    def set_theme(self, tokens: Tokens) -> None:
        super().set_theme(tokens)
        self.goals.tones = self.habits.tones = tokens.tones
        self.refresh()

    def refresh(self) -> None:
        today = date.today()
        self.day.setMaximumDate(QDate(today.year, today.month, today.day))
        self.habits.set_records(
            self._services.habits.habits(on=self.day.day()), lambda habit: habit.id
        )
        self.goals.set_records(self._services.goals.goals(), lambda goal: goal.id)

    def _show_actions(self) -> None:
        habit, goal = self.habits.current(), self.goals.current()
        for item in (
            self.done_button,
            self.pause_habit_button,
            self.edit_habit_button,
            self.delete_habit_button,
        ):
            item.setEnabled(habit is not None)
        for item in (self.pause_goal_button, self.edit_goal_button, self.delete_goal_button):
            item.setEnabled(goal is not None)
        self.done_button.setText("Mark not done" if habit and habit.is_done else "Mark done")
        self.pause_habit_button.setText("Resume" if habit and not habit.is_active else "Pause")
        self.pause_goal_button.setText("Resume" if goal and not goal.is_active else "Pause")

    # --- Habits -----------------------------------------------------------------------

    def new_habit(self) -> HabitDialog:
        return self._open(HabitDialog(self._services, parent=self))

    def edit_habit(self) -> HabitDialog | None:
        habit = self.habits.current()
        return self._open(HabitDialog(self._services, habit, self)) if habit else None

    def toggle_done(self) -> None:
        habit, day = self.habits.current(), self.day.day()
        if habit is not None:
            self._run(
                lambda: self._services.habits.set_done(habit.id, day, not habit.is_done),
                f"“{habit.name}” is {'not ' if habit.is_done else ''}done"
                f" for {labels.format_date(day)}",
            )

    def toggle_habit(self) -> None:
        habit = self.habits.current()
        if habit is not None:
            self._run(
                lambda: self._services.habits.set_active(habit.id, not habit.is_active),
                f"{'Paused' if habit.is_active else 'Resumed'} “{habit.name}”",
            )

    def delete_habit(self) -> None:
        habit = self.habits.current()
        if habit is not None:
            self._delete(self._services.habits.delete, habit.id, habit.name)

    # --- Goals ------------------------------------------------------------------------

    def new_goal(self) -> HealthGoalDialog | None:
        if not self._services.metrics.metrics(active_only=True):
            self.failed.emit("Show at least one metric under Analytics first")
            return None
        return self._open(HealthGoalDialog(self._services, parent=self))

    def edit_goal(self) -> HealthGoalDialog | None:
        goal = self.goals.current()
        return self._open(HealthGoalDialog(self._services, goal, self)) if goal else None

    def toggle_goal(self) -> None:
        goal = self.goals.current()
        if goal is not None:
            self._run(
                lambda: self._services.goals.set_active(goal.id, not goal.is_active),
                f"{'Paused' if goal.is_active else 'Resumed'} “{goal.name}”",
            )

    def delete_goal(self) -> None:
        goal = self.goals.current()
        if goal is not None:
            self._delete(self._services.goals.delete, goal.id, goal.name)
