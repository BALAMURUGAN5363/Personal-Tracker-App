"""Months, quarters and years side by side, and when money is spent."""

from __future__ import annotations

from datetime import date

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QLabel, QTableWidgetItem

from app.core.date_utils import DateRange, add_months
from app.core.money_utils import format_inr
from app.schemas.comparison import (
    Change,
    Figure,
    MonthToDate,
    PeriodComparison,
    SpendingPattern,
    YearRow,
    YearSummary,
)
from app.schemas.finance import PeriodPoint
from app.services.finance import FinanceServices
from app.ui import labels
from app.ui.components.chart_widget import (
    AllocationChart,
    BarRow,
    IncomeExpenseChart,
    LabelledBars,
)
from app.ui.components.inputs import ChoiceBox
from app.ui.components.month_picker import MonthPicker, QuarterPicker, YearPicker
from app.ui.components.record_table import RecordTable, TableColumn
from app.ui.components.spending_heatmap import SpendingHeatmap
from app.ui.pages.planning_page import PlanningPage
from app.ui.styles.tokens import Tokens

PREVIOUS, AVERAGE, LAST_YEAR, MONTH, QUARTER = (
    "previous",
    "average",
    "last_year",
    "month",
    "quarter",
)
_CURRENT, _PREVIOUS = 1, 2  # Columns whose headings name the periods.


def _tone(change: Change) -> str | None:
    if change.is_better is None:
        return None
    return "good" if change.is_better else "warn"


def _columns(first: str) -> list[TableColumn[Change]]:
    return [
        TableColumn(first, 118, _name),
        TableColumn("Current", 118, lambda c: format_inr(c.current_minor), is_amount=True),
        TableColumn("Previous", 118, lambda c: format_inr(c.previous_minor), is_amount=True),
        TableColumn(
            "Change", 118, lambda c: labels.signed_inr(c.change_minor), is_amount=True, tone=_tone
        ),
        TableColumn(
            "% change",
            84,
            lambda c: labels.signed_percent(c.change_percent),
            is_amount=True,
            tone=_tone,
        ),
    ]


def _name(change: Change) -> str:
    return labels.FIGURE[Figure(change.name)] if change.name in set(Figure) else change.name


def _period_name(start: date, end: date) -> str:
    if (start.year, start.month) == (end.year, end.month):
        return f"{start:%b %Y}"
    first = f"{start:%b}" if start.year == end.year else f"{start:%b %Y}"
    return f"{first} – {end:%b %Y}"


class MonthlyComparisonPage(PlanningPage[FinanceServices]):
    def __init__(self, services: FinanceServices, tokens: Tokens) -> None:
        super().__init__(services, tokens)
        self.data: PeriodComparison | None = None
        self.pace: MonthToDate | None = None
        self.year: YearSummary | None = None

        self.cards = self._add_cards(
            {
                "spent": "Spent this month so far",
                "projected": "Month-end spending (estimate)",
                "same_days": "Compared with last month",
            }
        )

        layout = self._add_section("Compare periods")
        today = date.today()
        self.month = MonthPicker()
        self.other_month = MonthPicker(add_months(today, -1))
        self.quarter = QuarterPicker()
        self.other_quarter = QuarterPicker(add_months(today, -3))
        self.against = ChoiceBox(
            [
                ("The month before", PREVIOUS),
                ("Average of the 3 months before", AVERAGE),
                ("Same month last year", LAST_YEAR),
                ("Any month", MONTH),
                ("Quarter with quarter", QUARTER),
            ]
        )
        self.against.setMinimumContentsLength(24)
        self.against.setAccessibleName("Compare with")
        for caption, widgets in (
            ("Show", (self.month, self.quarter)),
            ("Compare with", (self.against, self.other_month, self.other_quarter)),
        ):
            row = QHBoxLayout()
            row.setSpacing(8)
            label = QLabel(caption)
            label.setMinimumWidth(100)
            row.addWidget(label)
            for widget in widgets:
                row.addWidget(widget)
            row.addStretch(1)
            layout.addLayout(row)
        self.note = self._hint()
        layout.addWidget(self.note)
        self.figures = RecordTable(_columns("Figure"), "")
        self.categories = RecordTable(_columns("Category"), "No spending in either period")
        layout.addWidget(self.figures)
        layout.addWidget(self.categories)

        self.heatmap = SpendingHeatmap(tokens)
        self.weekdays = LabelledBars("Average by day of the week", "No spending yet", tokens)
        self.content.addWidget(self.heatmap)
        self.content.addWidget(self.weekdays)
        self.pattern_note = self._hint(
            "A stronger colour means more was spent. Averages include days without spending, "
            "and leave out days still to come."
        )
        self.content.addWidget(self.pattern_note)

        layout = self._add_section("Year summary")
        self.year_picker = YearPicker()
        row = QHBoxLayout()
        row.addWidget(self.year_picker)
        row.addStretch(1)
        layout.addLayout(row)
        self.months: RecordTable[YearRow] = RecordTable(
            [
                TableColumn("Month", 130, lambda r: f"{r.month:%B}" if r.month else "Year total"),
                TableColumn(
                    "Expenses", 150, lambda r: format_inr(r.expenditure_minor), is_amount=True
                ),
                TableColumn(
                    "Savings",
                    150,
                    lambda r: format_inr(r.savings_minor, parentheses=True),
                    is_amount=True,
                    tone=lambda r: "bad" if r.savings_minor < 0 else None,
                ),
                TableColumn("Income", 150, lambda r: format_inr(r.income_minor), is_amount=True),
            ],
            "",
            max_rows=13,
        )
        layout.addWidget(self.months)
        self.year_chart = IncomeExpenseChart(tokens)
        self.allocation = AllocationChart(tokens)
        self.content.addWidget(self.year_chart)
        self.content.addWidget(self.allocation)
        self.content.addWidget(
            self._hint(
                "Savings in the table is income less expenditure. Needs, wants and savings follow "
                "the envelopes, as explained under Budget, so their savings can differ."
            )
        )
        self.content.addStretch(1)

        self._charts = (self.heatmap, self.weekdays, self.year_chart, self.allocation)
        self._set_tones()
        self._show_pickers()
        self.against.currentIndexChanged.connect(self._on_choice)
        for picker in (self.month, self.other_month, self.quarter, self.other_quarter):
            picker.month_changed.connect(self._show_comparison)
        self.year_picker.month_changed.connect(self._show_year)

    def set_theme(self, tokens: Tokens) -> None:
        super().set_theme(tokens)
        for chart in self._charts:
            chart.set_theme(tokens)
        self._set_tones()
        if self.data is not None:
            self.refresh()

    def _set_tones(self) -> None:
        for table in (self.figures, self.categories, self.months):
            table.tones = self._tokens.tones

    def _on_choice(self) -> None:
        self._show_pickers()
        self._show_comparison()

    def _show_pickers(self) -> None:
        choice = self.against.value()
        self.month.setVisible(choice != QUARTER)
        self.quarter.setVisible(choice == QUARTER)
        self.other_month.setVisible(choice == MONTH)
        self.other_quarter.setVisible(choice == QUARTER)

    # --- Showing ----------------------------------------------------------------------

    def refresh(self) -> None:
        self.pace = self._services.comparison.month_to_date()
        self._show_pace(self.pace)
        self._show_comparison()
        self._show_year()

    def _show_pace(self, pace: MonthToDate) -> None:
        so_far = f"{pace.days_elapsed} of {labels.count(pace.days_in_month, 'day')}"
        self.cards["spent"].show_value(
            format_inr(pace.spent_minor),
            f"{so_far} · {format_inr(pace.daily_average_minor)} a day",
        )
        rough = "Very rough: only " if pace.days_elapsed < 7 else "Estimate from "
        self.cards["projected"].show_value(format_inr(pace.projected_minor), f"{rough}{so_far}")
        self.cards["same_days"].show_value(
            labels.signed_percent(pace.change_percent),
            f"{format_inr(pace.previous_spent_minor)} in its first"
            f" {labels.count(pace.previous_days, 'day')}",
        )

    def _compare(self) -> PeriodComparison:
        service, month = self._services.comparison, self.month.month()
        match self.against.value():
            case "average":
                return service.month_vs_average(month)
            case "last_year":
                return service.year_over_year(month)
            case "month":
                return service.months(month, self.other_month.month())
            case "quarter":
                return service.quarters(self.quarter.month(), self.other_quarter.month())
            case _:
                return service.month_over_month(month)

    def _show_comparison(self) -> None:
        self.data = data = self._compare()
        current = _period_name(data.current_start, data.current_end)
        previous = _period_name(data.previous_start, data.previous_end)
        self._show_note(data, current, previous)
        heading = previous if data.averaged_months is None else "Average"
        for table in (self.figures, self.categories):
            for column, text in ((_CURRENT, current), (_PREVIOUS, heading)):
                item = QTableWidgetItem(text)
                item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                table.setHorizontalHeaderItem(column, item)
        self.figures.set_records(data.figures, lambda c: c.name)
        self.categories.set_records(data.categories, lambda c: c.name)
        period = DateRange(data.current_start, data.current_end)
        self._show_pattern(self._services.comparison.pattern(period), current)

    def _show_note(self, data: PeriodComparison, current: str, previous: str) -> None:
        parts = []
        if data.averaged_months is not None:
            parts.append(
                f"The average covers {labels.count(data.averaged_months, 'month')} of {previous}."
                if data.averaged_months
                else f"There is nothing to average in {previous}."
            )
        if data.days_elapsed == 0:
            parts.append(f"{current} has not started yet.")
        elif data.is_under_way:
            parts.append(
                f"{current} is still under way ({data.days_elapsed} of {data.days_total} days)"
                " and is compared with full months."
            )
        parts.append("% change is N/A when the earlier amount is zero or a deficit.")
        self.note.setText(" ".join(parts))

    def _show_pattern(self, pattern: SpendingPattern, period: str) -> None:
        self.heatmap.title.setText(f"Spending by day, {period}")
        self.weekdays.title.setText(f"Average by day of the week, {period}")
        self.heatmap.set_days(pattern.days, pattern.highest_minor)
        highest = max((day.average_minor or 0 for day in pattern.weekdays), default=0)
        self.weekdays.set_bars(
            [
                BarRow(
                    labels.WEEKDAYS[day.weekday],
                    (day.average_minor or 0) / highest,
                    format_inr(day.average_minor),
                    labels.count(day.days, "day"),
                )
                for day in pattern.weekdays
            ]
            if highest
            else []
        )

    def _show_year(self) -> None:
        year = self.year_picker.month().year
        self.year = summary = self._services.comparison.year_summary(year)
        self.months.set_records([*summary.months, summary.total], lambda r: r.month)
        self.year_chart.set_points(
            [
                PeriodPoint(
                    start=row.month,
                    income_minor=row.income_minor,
                    expenditure_minor=row.expenditure_minor,
                )
                for row in summary.months
                if row.month is not None
            ]
        )
        self.year_chart.title.setText(f"Income vs expenses, {year}")
        self.allocation.set_rows(self._services.budget.analysis(year).months)
        self.allocation.title.setText(f"50/30/20 by month, {year}")
