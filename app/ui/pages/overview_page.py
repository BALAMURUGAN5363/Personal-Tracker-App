"""The home screen: this month's money, today's health, and what needs attention."""

from __future__ import annotations

from collections.abc import Sequence

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QResizeEvent, QShowEvent
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from app.core.constants import NOT_AVAILABLE
from app.core.money_utils import format_inr, format_percent
from app.schemas.health import HealthGoalRead
from app.schemas.overview import Insight, Overview
from app.schemas.planning import GoalRead
from app.services.health.analytics_service import CAUSATION_NOTE
from app.services.overview_service import MISSING_DAYS, OverviewService, is_reached
from app.ui import labels
from app.ui.components.summary_card import set_tone
from app.ui.pages.finance_dashboard import clear_grid
from app.ui.pages.planning_page import PlanningPage, button
from app.ui.styles.tokens import Tokens

TWO_COLUMN_WIDTH = 860
# Longer lists are cut with a line saying how many more there are.
MAX_ROWS = 6
_RIGHT = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
_TOP = Qt.AlignmentFlag.AlignTop

type _Row = tuple[str, str, str, str | None]


class OverviewPage(PlanningPage[OverviewService]):
    log_requested = Signal()
    expense_requested = Signal()
    payments_requested = Signal(object)  # A date in the month to show.

    def __init__(self, title: str, service: OverviewService, tokens: Tokens) -> None:
        super().__init__(service, tokens)
        self.data: Overview | None = None
        self._shows_all = False
        outer = self.layout()
        assert isinstance(outer, QVBoxLayout)
        outer.setContentsMargins(32, 28, 24, 16)
        outer.setSpacing(12)

        header = QHBoxLayout()
        header.setSpacing(8)
        heading = QLabel(title)
        heading.setObjectName("pageTitle")
        self.day = QLabel()
        self.day.setObjectName("hint")
        self.log_button = button("Log health", self.log_requested.emit)
        self.log_button.setToolTip("Log health (Ctrl+H)")
        self.expense_button = button("Add expense", self.expense_requested.emit, primary=True)
        self.expense_button.setToolTip("Add expense (Ctrl+E)")
        header.addWidget(heading)
        header.addSpacing(8)
        header.addWidget(self.day, alignment=Qt.AlignmentFlag.AlignBottom)
        header.addStretch(1)
        header.addWidget(self.log_button)
        header.addWidget(self.expense_button)
        outer.insertLayout(0, header)

        self.cards = self._add_cards(
            {
                "income": "Income this month",
                "expenditure": "Expenditure this month",
                "savings": "Savings this month",
                "unwanted": "Confirmed unwanted spend",
                "total": "Total balance in 3 accounts",
                "payments": "Pending payments",
                "entry": "Today's health entry",
                "habits": "Habits done",
                "missing": "Missing daily records",
            }
        )

        self.all_button = button("Show all", self._toggle_all)
        layout = self._add_section("Insights", self.all_button)
        self.insights = QGridLayout()
        self.insights.setHorizontalSpacing(16)
        self.insights.setVerticalSpacing(10)
        self.insights.setColumnStretch(1, 1)
        layout.addLayout(self.insights)

        self.view_button = button("View payments", self._view_payments)
        self._panels: list[QWidget] = []
        self._grid = QGridLayout()
        self._grid.setSpacing(12)
        self.payments = self._add_panel("Pending payments", self.view_button)
        self.goals = self._add_panel("Upcoming goals")
        self.habits = self._add_panel("Habits")
        self.links = self._add_panel("Possible links")
        self.content.addLayout(self._grid)
        self.content.addStretch(1)
        self._arrange()

    def _add_panel(self, title: str, *buttons: QWidget) -> QGridLayout:
        layout = self._add_section(title, *buttons)
        panel = layout.parentWidget()
        self._panels.append(panel)
        self._grid.addWidget(panel, len(self._panels) - 1, 0)
        rows = QGridLayout()
        rows.setHorizontalSpacing(16)
        rows.setVerticalSpacing(8)
        rows.setColumnStretch(0, 1)
        layout.addLayout(rows)
        layout.addStretch(1)
        return rows

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._arrange()

    def _arrange(self) -> None:
        columns = 2 if self.width() >= TWO_COLUMN_WIDTH else 1
        for index, panel in enumerate(self._panels):
            self._grid.addWidget(panel, index // columns, index % columns)
        self._grid.setColumnStretch(0, 1)
        self._grid.setColumnStretch(1, columns - 1)

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self.refresh()

    # --- Showing ----------------------------------------------------------------------

    def refresh(self) -> None:
        self.data = data = self._services.overview()
        weekday = labels.WEEKDAYS[data.day.weekday()]
        self.day.setText(f"{weekday}, {labels.format_date(data.day)}")
        self._show_money(data)
        self._show_health(data)
        self._show_insights(data.insights)
        self._show_payments(data)
        self._show_goals(data)
        self._fill(
            self.habits,
            [_habit_row(habit.name, is_reached(habit)) for habit in data.habits.habits],
            "No habits yet. Add one under Health, Habits and goals",
        )
        self._show_links(data)

    def _show_money(self, data: Overview) -> None:
        summary, pace = data.summary, data.pace

        def money(key: str, amount: int, caption: str) -> None:
            self.cards[key].show_value(format_inr(amount), caption, negative=amount < 0)

        money("income", summary.income_minor, "Earned income only")
        money(
            "expenditure",
            summary.expenditure_minor,
            f"Estimate {format_inr(pace.projected_minor)} by month end",
        )
        rate = format_percent(summary.savings_rate)
        money(
            "savings",
            summary.savings_minor,
            "No income yet" if rate == NOT_AVAILABLE else f"{rate} of income",
        )
        share = format_percent(summary.unwanted_share)
        money(
            "unwanted",
            summary.unwanted_minor,
            "No spending yet" if share == NOT_AVAILABLE else f"{share} of expenditure",
        )
        money("total", summary.total_balance_minor, f"On {labels.format_date(data.month_end)}")
        overdue = sum(item.is_overdue for item in data.payments)
        self.cards["payments"].show_value(
            str(len(data.payments)),
            f"{format_inr(data.payments_minor)}{f' · {overdue} overdue' if overdue else ''}"
            if data.payments
            else "Nothing left to pay this month",
        )
        set_tone(self.cards["payments"].value, "bad" if overdue else None)

    def _show_health(self, data: Overview) -> None:
        entry = data.entry
        logged = len(entry.values) if entry else 0
        self.cards["entry"].show_value(
            "Logged" if entry else "Not logged",
            f"{labels.count(logged, 'value')} filled in" if entry else "Press Ctrl+H to log today",
        )
        set_tone(self.cards["entry"].value, "good" if entry else "warn")
        habits = data.habits
        self.cards["habits"].show_value(
            format_percent(habits.percent),
            f"{habits.done} of {labels.count(habits.total, 'habit')} for now"
            if habits.total
            else "No active habits",
        )
        missing = len(data.missing_days)
        gap = data.days_since_finance_entry
        finance = (
            "no transactions yet"
            if gap is None
            else "last transaction today"
            if gap == 0
            else f"last transaction {labels.count(gap, 'day')} ago"
        )
        self.cards["missing"].show_value(
            labels.count(missing, "day") if missing else "None",
            f"Health, last {MISSING_DAYS} days",
        )
        days = ", ".join(labels.format_date(day) for day in data.missing_days)
        self.cards["missing"].caption.setToolTip(
            f"{f'No health entry on {days}' if missing else 'No health entry missing'}\n"
            f"Finance: {finance}"
        )
        set_tone(self.cards["missing"].value, "warn" if missing else None)

    def _toggle_all(self) -> None:
        self._shows_all = not self._shows_all
        if self.data is not None:
            self._show_insights(self.data.insights)

    def _show_insights(self, insights: Sequence[Insight]) -> None:
        clear_grid(self.insights)
        shown = insights if self._shows_all else insights[:MAX_ROWS]
        self.all_button.setVisible(len(insights) > MAX_ROWS)
        self.all_button.setText("Show fewer" if self._shows_all else f"Show all {len(insights)}")
        if not insights:
            self.insights.addWidget(self._hint("Nothing stands out."), 0, 0, 1, 3)
        for row, insight in enumerate(shown):
            level = QLabel(labels.INSIGHT_LEVEL[insight.level])
            set_tone(level, labels.INSIGHT_TONE[insight.level])
            self.insights.addWidget(level, row, 0, _TOP)
            words = QVBoxLayout()
            words.setSpacing(1)
            title = QLabel(insight.title)
            title.setObjectName("strong")
            title.setWordWrap(True)
            words.addWidget(title)
            words.addWidget(self._hint(insight.detail))
            holder = QWidget()
            words.setContentsMargins(0, 0, 0, 0)
            holder.setLayout(words)
            self.insights.addWidget(holder, row, 1)
            area = self._hint(labels.INSIGHT_AREA[insight.area])
            area.setWordWrap(False)
            self.insights.addWidget(area, row, 2, _TOP)

    def _show_payments(self, data: Overview) -> None:
        self.view_button.setVisible(bool(data.payments))
        self._fill(
            self.payments,
            [
                (
                    item.name,
                    f"{'Was due' if item.is_overdue else 'Due'} {labels.format_date(item.due_on)}",
                    format_inr(item.amount_minor) if item.amount_minor else "Varies",
                    "bad" if item.is_overdue else None,
                )
                for item in data.payments
            ],
            "Nothing left to pay this month",
        )

    def _view_payments(self) -> None:
        if self.data is not None and self.data.payments:
            self.payments_requested.emit(self.data.payments[0].due_on)

    def _show_goals(self, data: Overview) -> None:
        self._fill(
            self.goals,
            [
                *(_money_goal(goal) for goal in data.goals),
                *(_health_goal(goal) for goal in data.health_goals),
            ],
            "No open goals. Add one under Finance or Health",
        )

    def _show_links(self, data: Overview) -> None:
        clear_grid(self.links)
        for index, link in enumerate(data.links):
            r = NOT_AVAILABLE if link.coefficient is None else f"{link.coefficient:+}"
            value = QLabel(f"r = {r}")
            value.setAlignment(_RIGHT)
            self.links.addWidget(QLabel(link.title), index * 2, 0)
            self.links.addWidget(value, index * 2, 1)
            self.links.addWidget(
                self._hint(f"{link.strength}. {link.pairing}."), index * 2 + 1, 0, 1, 2
            )
        self.links.addWidget(self._hint(CAUSATION_NOTE), len(data.links) * 2, 0, 1, 2)

    def _fill(self, grid: QGridLayout, rows: Sequence[_Row], empty: str) -> None:
        clear_grid(grid)
        if not rows:
            grid.addWidget(self._hint(empty), 0, 0)
        for index, (name, state, value, tone) in enumerate(rows[:MAX_ROWS]):
            title, status, figure = QLabel(name), QLabel(state), QLabel(value)
            title.setWordWrap(True)
            set_tone(status, tone)
            for column, label in enumerate((title, status, figure)):
                if column:
                    label.setAlignment(_RIGHT)
                grid.addWidget(label, index, column)
        if len(rows) > MAX_ROWS:
            grid.addWidget(self._hint(f"{len(rows) - MAX_ROWS} more"), MAX_ROWS, 0)


def _habit_row(name: str, is_done: bool) -> _Row:
    return name, "Done" if is_done else "Not yet", "", "good" if is_done else None


def _money_goal(goal: GoalRead) -> _Row:
    if goal.target_date is None:
        when = "No date"
    else:
        when = f"{'Was due' if goal.is_late else 'By'} {labels.format_date(goal.target_date)}"
    return goal.name, when, format_percent(goal.progress_percent), "bad" if goal.is_late else None


def _health_goal(goal: HealthGoalRead) -> _Row:
    assert goal.current is not None
    state = goal.current.state
    return (
        goal.name,
        labels.HEALTH_GOAL_STATE[state],
        labels.with_unit(goal.current.actual, goal.metric.unit),
        labels.HEALTH_GOAL_TONE.get(state),
    )
