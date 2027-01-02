"""Shared chart parts, and the finance charts: grouped columns, a trend line and labelled bars.

Floats appear here only as screen coordinates. Every figure shown as text comes from the
integer paise supplied by the services.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal

from PySide6.QtCharts import (
    QAbstractSeries,
    QBarSeries,
    QBarSet,
    QCategoryAxis,
    QChart,
    QChartView,
    QLineSeries,
)
from PySide6.QtCore import QEvent, QMargins, QPointF, QRect, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPen,
    QResizeEvent,
)
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QStackedLayout,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from app.core.money_utils import format_compact, format_inr, format_percent, percent_of
from app.schemas.finance import PeriodPoint
from app.schemas.planning import AnalysisRow
from app.ui.labels import format_date
from app.ui.styles.tokens import Tokens

MAX_COLUMN_PX = 24
# A month far outside this is drawn to the edge. Its tooltip and table row stay exact.
PERCENT_LIMITS = (-100, 200)
MAX_X_LABELS = 7
CHART_HEIGHT = 230


def nice_ticks(highest_minor: int, count: int = 4) -> list[int]:
    """Round axis values from zero to at least ``highest_minor``."""
    step = 1
    while True:
        for multiple in (1, 2, 5):
            if step * multiple * count >= highest_minor and step * multiple >= 100:
                size = step * multiple
                return [size * n for n in range(-(-highest_minor // size) + 1)] or [0]
        step *= 10


class ChartCard(QFrame):
    """A titled card that says so when there is nothing to draw."""

    def __init__(self, title: str, empty_text: str) -> None:
        super().__init__()
        self.setObjectName("card")
        self.setMinimumWidth(320)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 12, 16, 12)
        outer.setSpacing(6)
        self._header = QHBoxLayout()
        self.title = QLabel(title)
        self.title.setObjectName("sectionTitle")
        self._header.addWidget(self.title)
        self._header.addStretch(1)
        outer.addLayout(self._header)

        self._stack = QStackedLayout()
        self._empty = QLabel(empty_text)
        self._empty.setObjectName("hint")
        self._empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._stack.addWidget(self._empty)
        outer.addLayout(self._stack, stretch=1)

    @property
    def is_empty(self) -> bool:
        return self._stack.currentWidget() is self._empty

    def _show(self, content: QWidget | None) -> None:
        self._stack.setCurrentWidget(content or self._empty)


class LegendKey(QWidget):
    def __init__(self, text: str) -> None:
        super().__init__()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        self._swatch = QFrame()
        self._swatch.setFixedSize(10, 10)
        label = QLabel(text)
        label.setObjectName("hint")
        layout.addWidget(self._swatch)
        layout.addWidget(label)

    def set_colour(self, colour: str) -> None:
        self._swatch.setStyleSheet(f"background-color: {colour}; border-radius: 2px;")


class _PlotView(QChartView):
    """Shows the figures for the nearest point wherever the mouse is over the plot."""

    def __init__(self) -> None:
        super().__init__()
        self.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setStyleSheet("background: transparent;")
        self.setMinimumHeight(CHART_HEIGHT)
        self.setMouseTracking(True)
        self.count = 0
        self.describe: Callable[[int], str] = lambda _index: ""
        self.resized: Callable[[], None] = lambda: None
        self.guide_colour = "#888888"
        self._hovered: int | None = None

    def index_at(self, x: float) -> int | None:
        series = self.chart().series()
        if not series or not self.count:
            return None
        value = self.chart().mapToValue(QPointF(x, 0), series[0]).x()
        return min(max(round(value), 0), self.count - 1)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        position = event.position()
        inside = self.chart().plotArea().contains(position)
        index = self.index_at(position.x()) if inside else None
        if index is not None:
            QToolTip.showText(event.globalPosition().toPoint(), self.describe(index), self)
        else:
            QToolTip.hideText()
        self._set_hovered(index)

    def leaveEvent(self, event: QEvent) -> None:
        self._set_hovered(None)
        super().leaveEvent(event)

    def _set_hovered(self, index: int | None) -> None:
        if index != self._hovered:
            self._hovered = index
            self.viewport().update()

    def drawForeground(self, painter: QPainter, rect: QRectF | QRect) -> None:
        super().drawForeground(painter, rect)
        if self._hovered is None or self._hovered >= self.count:
            return
        plot = self.chart().plotArea()
        x = self.chart().mapToPosition(QPointF(self._hovered, 0), self.chart().series()[0]).x()
        painter.setPen(QPen(QColor(self.guide_colour), 1))
        painter.drawLine(QPointF(x, plot.top()), QPointF(x, plot.bottom()))

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self.resized()


class PeriodChart(ChartCard):
    """Base for charts with time along the bottom and, unless overridden, rupees up the side."""

    _max_labels = MAX_X_LABELS

    def __init__(self, title: str, empty_text: str, tokens: Tokens) -> None:
        super().__init__(title, empty_text)
        self._tokens = tokens
        self._points: Sequence[PeriodPoint] = []
        self._daily = False
        self.view = _PlotView()
        self.view.describe = self._describe
        self._stack.addWidget(self.view)

    def set_theme(self, tokens: Tokens) -> None:
        self._tokens = tokens
        self._draw()

    def _describe(self, index: int) -> str:
        raise NotImplementedError

    def _series(self) -> QAbstractSeries:
        raise NotImplementedError

    def _all_series(self) -> list[QAbstractSeries]:
        """In drawing order. The first one places the mouse."""
        return [self._series()]

    def _days(self) -> list[date]:
        """The first day of each position along the bottom."""
        return [point.start for point in self._points]

    def _highest(self) -> int:
        raise NotImplementedError

    def _name(self, day: date) -> str:
        return format_date(day) if self._daily else f"{day:%b %Y}"

    def _draw(self) -> None:
        highest = self._highest()
        if not highest:
            self._show(None)
            return
        self._show(self.view)

        chart = QChart()
        chart.legend().hide()
        chart.setBackgroundVisible(False)
        chart.setMargins(QMargins(0, 0, 18, 0))  # Room for the last date.
        drawn = self._all_series()
        for series in drawn:
            chart.addSeries(series)
        for axis, side in (
            (self._time_axis(), Qt.AlignmentFlag.AlignBottom),
            (self._value_axis(highest), Qt.AlignmentFlag.AlignLeft),
        ):
            axis.setLabelsPosition(QCategoryAxis.AxisLabelsPosition.AxisLabelsPositionOnValue)
            axis.setLabelsFont(self._label_font())
            axis.setLabelsColor(QColor(self._tokens.text_muted))
            axis.setGridLineColor(QColor(self._tokens.border))
            axis.setLinePen(QPen(QColor(self._tokens.border), 1))
            chart.addAxis(axis, side)
            for series in drawn:
                series.attachAxis(axis)

        self.view.count = len(self._days())
        self.view.guide_colour = self._tokens.text_muted
        old = self.view.chart()
        self.view.setChart(chart)
        # setChart hands the previous chart back to the caller.
        old.deleteLater()

    def _label_font(self) -> QFont:
        font = QFont(self.font())
        font.setPixelSize(12)
        return font

    def _time_axis(self) -> QCategoryAxis:
        axis = QCategoryAxis()
        axis.setGridLineVisible(False)
        days = self._days()
        axis.setRange(-0.5, len(days) - 0.5)
        axis.setStartValue(-0.5)
        step = -(-len(days) // self._max_labels)
        for index in range(0, len(days), step):
            day = days[index]
            axis.append(f"{day.day} {day:%b}" if self._daily else f"{day:%b %y}", index)
        return axis

    def _value_axis(self, highest: int) -> QCategoryAxis:
        axis = QCategoryAxis()
        ticks = nice_ticks(highest)
        axis.setRange(0, ticks[-1])
        for tick in ticks:
            axis.append(format_compact(tick), tick)
        return axis


class IncomeExpenseChart(PeriodChart):
    def __init__(self, tokens: Tokens) -> None:
        super().__init__("Income vs expenses", "No income or expenses in this period", tokens)
        self._income_key, self._spending_key = LegendKey("Income"), LegendKey("Expenses")
        self._header.addWidget(self._income_key)
        self._header.addSpacing(8)
        self._header.addWidget(self._spending_key)
        self._bars: QBarSeries | None = None
        self.view.resized = self._fit_columns

    def set_points(self, points: Sequence[PeriodPoint]) -> None:
        self._points = points
        self._draw()

    def _draw(self) -> None:
        self._income_key.set_colour(self._tokens.income)
        self._spending_key.set_colour(self._tokens.spending)
        super()._draw()
        self._fit_columns()

    def _highest(self) -> int:
        return max((max(p.income_minor, p.expenditure_minor) for p in self._points), default=0)

    def _series(self) -> QBarSeries:
        self._bars = QBarSeries()
        for name, colour, values in (
            ("Income", self._tokens.income, [p.income_minor for p in self._points]),
            ("Expenses", self._tokens.spending, [p.expenditure_minor for p in self._points]),
        ):
            columns = QBarSet(name)
            columns.setColor(QColor(colour))
            columns.setPen(QPen(QColor(self._tokens.surface), 2))
            columns.append([float(value) for value in values])
            self._bars.append(columns)
        return self._bars

    def _fit_columns(self) -> None:
        width = self.view.chart().plotArea().width()
        if self._bars is not None and self._points and width > 0:
            slot = width / len(self._points)
            self._bars.setBarWidth(min(0.8, 2 * MAX_COLUMN_PX / slot))

    def _describe(self, index: int) -> str:
        point = self._points[index]
        return (
            f"{self._name(point.start)}\nIncome: {format_inr(point.income_minor)}\n"
            f"Expenses: {format_inr(point.expenditure_minor)}"
        )


class AllocationChart(PeriodChart):
    """Needs, wants and savings as a share of each month's income.

    Savings can be negative, so the columns grow up and down from a zero line.
    """

    _max_labels = 12

    def __init__(self, tokens: Tokens) -> None:
        super().__init__("Needs, wants and savings by month", "No income in this year", tokens)
        self._rows: Sequence[AnalysisRow] = []
        self._keys = [LegendKey(name) for name in ("Needs", "Wants", "Savings")]
        for key in self._keys:
            self._header.addWidget(key)
            self._header.addSpacing(8)
        self._bars: QBarSeries | None = None
        self.view.resized = self._fit_columns

    def set_rows(self, rows: Sequence[AnalysisRow]) -> None:
        self._rows = [row for row in rows if row.month is not None]
        self._points = [
            PeriodPoint(start=row.month, income_minor=row.income_minor, expenditure_minor=0)
            for row in self._rows
            if row.month is not None
        ]
        self._draw()

    def _draw(self) -> None:
        colours = (self._tokens.needs, self._tokens.wants, self._tokens.savings)
        for key, colour in zip(self._keys, colours, strict=True):
            key.set_colour(colour)
        super()._draw()
        self._fit_columns()

    def _percentages(self) -> list[list[Decimal]]:
        low, high = PERCENT_LIMITS
        return [
            [min(max(value or Decimal(0), Decimal(low)), Decimal(high)) for value in values]
            for values in (
                [row.needs_percent for row in self._rows],
                [row.wants_percent for row in self._rows],
                [row.savings_percent for row in self._rows],
            )
        ]

    def _highest(self) -> int:
        """Not zero when any month has income, which is what makes a percentage."""
        return 1 if any(row.income_minor for row in self._rows) else 0

    def _value_axis(self, highest: int) -> QCategoryAxis:
        values = [value for series in self._percentages() for value in series]
        step = 25 if max(values) - min(values) <= 125 else 50
        low = int((min([Decimal(0), *values]) / step).to_integral_value(ROUND_FLOOR)) * step
        high = int((max([Decimal(0), *values]) / step).to_integral_value(ROUND_CEILING)) * step
        axis = QCategoryAxis()
        axis.setRange(low, high)
        axis.setStartValue(low)
        for tick in range(low, high + step, step):
            axis.append(f"{tick}%", tick)
        return axis

    def _series(self) -> QBarSeries:
        self._bars = QBarSeries()
        colours = (self._tokens.needs, self._tokens.wants, self._tokens.savings)
        for name, colour, values in zip(
            ("Needs", "Wants", "Savings"), colours, self._percentages(), strict=True
        ):
            columns = QBarSet(name)
            columns.setColor(QColor(colour))
            columns.setPen(QPen(QColor(self._tokens.surface), 2))
            columns.append([float(value) for value in values])
            self._bars.append(columns)
        return self._bars

    def _fit_columns(self) -> None:
        width = self.view.chart().plotArea().width()
        if self._bars is not None and self._rows and width > 0:
            slot = width / len(self._rows)
            self._bars.setBarWidth(min(0.8, 3 * MAX_COLUMN_PX / slot))

    def _describe(self, index: int) -> str:
        row = self._rows[index]
        assert row.month is not None
        return (
            f"{self._name(row.month)}\n"
            f"Needs: {format_percent(row.needs_percent)}\n"
            f"Wants: {format_percent(row.wants_percent)}\n"
            f"Savings: {format_percent(row.savings_percent)}"
        )


class SpendingTrendChart(PeriodChart):
    def __init__(self, tokens: Tokens) -> None:
        super().__init__("Spending trend", "No spending in this period", tokens)

    def set_points(self, points: Sequence[PeriodPoint], *, daily: bool) -> None:
        self._points = points
        self._daily = daily
        self.title.setText(f"Spending trend by {'day' if daily else 'month'}")
        self._draw()

    def _highest(self) -> int:
        return max((p.expenditure_minor for p in self._points), default=0)

    def _series(self) -> QLineSeries:
        line = QLineSeries()
        pen = QPen(QColor(self._tokens.spending), 2)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        line.setPen(pen)
        line.append([QPointF(i, p.expenditure_minor) for i, p in enumerate(self._points)])
        # One point makes no line, so mark it.
        line.setPointsVisible(len(self._points) == 1)
        return line

    def _describe(self, index: int) -> str:
        point = self._points[index]
        return f"{self._name(point.start)}\nSpent: {format_inr(point.expenditure_minor)}"


class _Bar(QWidget):
    """A horizontal bar filling a share of its width."""

    def __init__(self, share: float, colour: str) -> None:
        super().__init__()
        self._share = share
        self._colour = QColor(colour)
        self.setFixedHeight(14)
        self.setMinimumWidth(60)

    def paintEvent(self, event: QPaintEvent) -> None:
        if self._share <= 0:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(self._colour)
        width = max(2.0, self.width() * self._share)
        # Rounded at the value end only: the left corners are drawn outside the widget.
        painter.drawRoundedRect(QRectF(-4, 0, width + 4, self.height()), 4, 4)


@dataclass(frozen=True, slots=True)
class BarRow:
    """``fill`` is how much of the width the bar takes, from 0 to 1."""

    name: str
    fill: float
    value: str
    hint: str = ""


class LabelledBars(ChartCard):
    """Horizontal bars, each with its name and value in words."""

    def __init__(self, title: str, empty_text: str, tokens: Tokens) -> None:
        super().__init__(title, empty_text)
        self._tokens = tokens
        self._bars: list[BarRow] = []
        self._content: QWidget | None = None

    @property
    def bars(self) -> list[BarRow]:
        return list(self._bars)

    def set_bars(self, bars: Sequence[BarRow]) -> None:
        self._bars = list(bars)
        self._draw()

    def set_theme(self, tokens: Tokens) -> None:
        self._tokens = tokens
        self._draw()

    def _colour(self) -> str:
        return self._tokens.spending

    def _draw(self) -> None:
        if self._content is not None:
            self._stack.removeWidget(self._content)
            self._content.deleteLater()
            self._content = None
        if not self._bars:
            self._show(None)
            return
        self._content = QWidget()
        grid = QGridLayout(self._content)
        grid.setContentsMargins(0, 4, 0, 0)
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(8)
        grid.setColumnStretch(1, 1)
        for row, bar in enumerate(self._bars):
            value, hint = QLabel(bar.value), QLabel(bar.hint)
            hint.setObjectName("hint")
            for label in (value, hint):
                label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            grid.addWidget(QLabel(bar.name), row, 0)
            grid.addWidget(_Bar(bar.fill, self._colour()), row, 1)
            grid.addWidget(value, row, 2)
            grid.addWidget(hint, row, 3)
        grid.setRowStretch(len(self._bars), 1)
        self._stack.addWidget(self._content)
        self._show(self._content)


class BarListChart(LabelledBars):
    """Amounts compared as bars, each with its value and share of the total."""

    def __init__(self, title: str, empty_text: str, tokens: Tokens, *, max_rows: int = 8) -> None:
        super().__init__(title, empty_text, tokens)
        self._max_rows = max_rows
        self._rows: list[tuple[str, int]] = []

    @property
    def rows(self) -> list[tuple[str, int]]:
        return list(self._rows)

    def set_rows(self, rows: Sequence[tuple[str, int]]) -> None:
        """Show ``rows`` in the order given, folding any that do not fit into the last."""
        shown = list(rows)
        if len(shown) > self._max_rows:
            keep = self._max_rows - 1
            rest = shown[keep:]
            shown = [*shown[:keep], (f"{len(rest)} others", sum(amount for _, amount in rest))]
        self._rows = shown
        total = sum(amount for _, amount in shown)
        highest = max((amount for _, amount in shown), default=0)
        self.set_bars(
            [
                BarRow(
                    name,
                    amount / highest,
                    format_inr(amount),
                    format_percent(percent_of(amount, total)),
                )
                for name, amount in shown
            ]
            if total
            else []
        )
