"""Health charts: one metric day by day, and shares as bars."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal

from PySide6.QtCharts import QAbstractSeries, QBarSeries, QBarSet, QCategoryAxis, QLineSeries
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QPen

from app.core.constants import ChartType, MetricDataType
from app.schemas.health import MetricRead, TrendPoint
from app.ui.components.chart_widget import MAX_COLUMN_PX, LabelledBars, LegendKey, PeriodChart
from app.ui.labels import format_number, metric_title, with_unit
from app.ui.styles.tokens import Tokens

# Past this many days single values blur together, so only their average is drawn.
MAX_DAILY_POINTS = 92
# Up to this many days each value on a line gets a dot.
MAX_DOTS = 31


def axis_ticks(low: Decimal, high: Decimal, count: int = 4) -> list[Decimal]:
    """Round values that cover ``low`` to ``high``, always at least two."""
    if high <= low:
        high = low + 1
    size = Decimal(1).scaleb((high - low).adjusted() - 2)
    while True:
        for multiple in (1, 2, 5):
            step = size * multiple
            first = (low / step).to_integral_value(ROUND_FLOOR)
            last = (high / step).to_integral_value(ROUND_CEILING)
            if last - first <= count:
                return [step * (first + n) for n in range(int(last - first) + 1)]
        size *= 10


def _axis_text(value: Decimal) -> str:
    if abs(value) >= 10_000:
        return f"{format_number(value / 1_000)}K"
    return format_number(value)


class MetricTrendChart(PeriodChart):
    """Each day's value with its 7-day average. Days that were not logged stay empty."""

    def __init__(self, title: str, tokens: Tokens) -> None:
        super().__init__(title, "Nothing logged in this period", tokens)
        self._metric: MetricRead | None = None
        self._trend: Sequence[TrendPoint] = []
        self._keys = {
            "daily": LegendKey("Each day"),
            "average": LegendKey("7-day average"),
            "target": LegendKey("Target"),
        }
        for key in self._keys.values():
            self._header.addWidget(key)
            self._header.addSpacing(8)
        self._bars: QBarSeries | None = None
        self._daily = True
        self.view.resized = self._fit_columns

    def set_trend(self, metric: MetricRead, points: Sequence[TrendPoint]) -> None:
        self._metric = metric
        self._trend = points
        self._draw()

    @property
    def shows_days(self) -> bool:
        return len(self._trend) <= MAX_DAILY_POINTS

    def _has_columns(self) -> bool:
        return (
            self._metric is not None
            and self._metric.chart_type is ChartType.BAR
            and self.shows_days
        )

    def _target(self) -> Decimal | None:
        if self._metric is None or self._metric.default_target is None:
            return None
        return Decimal(str(self._metric.default_target))

    def _draw(self) -> None:
        colours = {
            "daily": self._tokens.income,
            "average": self._tokens.spending,
            "target": self._tokens.text_muted,
        }
        for name, key in self._keys.items():
            key.set_colour(colours[name])
        self._bars = None
        super()._draw()
        self._keys["daily"].setVisible(not self.is_empty and self.shows_days)
        self._keys["average"].setVisible(not self.is_empty)
        self._keys["target"].setVisible(not self.is_empty and self._target() is not None)
        self._fit_columns()

    def _highest(self) -> int:
        """Not zero once anything was logged, even if all of it was zero."""
        return int(any(point.value is not None for point in self._trend))

    def _days(self) -> list[date]:
        return [point.day for point in self._trend]

    def _all_series(self) -> list[QAbstractSeries]:
        drawn: list[QAbstractSeries] = []
        daily = [point.value for point in self._trend]
        if self._has_columns():
            self._bars = QBarSeries()
            columns = QBarSet("Each day")
            columns.setColor(QColor(self._tokens.income))
            columns.setPen(QPen(Qt.PenStyle.NoPen))
            columns.append([float(value or 0) for value in daily])
            self._bars.append(columns)
            drawn.append(self._bars)
        target = self._target()
        if target is not None:
            line = QLineSeries()
            pen = QPen(QColor(self._tokens.text_muted), 1.5)
            pen.setDashPattern([4, 3])
            line.setPen(pen)
            line.append([QPointF(x, float(target)) for x in (-0.5, len(self._trend) - 0.5)])
            drawn.append(line)
        if self.shows_days and not self._has_columns():
            drawn += _lines(daily, self._tokens.income, dots=len(daily) <= MAX_DOTS)
        drawn += _lines([point.average_7 for point in self._trend], self._tokens.spending)
        return drawn

    def _value_axis(self, highest: int) -> QCategoryAxis:
        values = [point.average_7 for point in self._trend]
        if self.shows_days:
            values += [point.value for point in self._trend]
        values.append(self._target())
        shown = [value for value in values if value is not None]
        low, high = min(shown), max(shown)
        metric = self._metric
        if metric is not None and metric.data_type is MetricDataType.RATING:
            low, high = Decimal(str(metric.min_value)), Decimal(str(metric.max_value))
        if self._has_columns():
            low = min(low, Decimal(0))
        ticks = axis_ticks(low, high)
        axis = QCategoryAxis()
        axis.setRange(float(ticks[0]), float(ticks[-1]))
        axis.setStartValue(float(ticks[0]))
        for tick in ticks:
            axis.append(_axis_text(tick), float(tick))
        return axis

    def _fit_columns(self) -> None:
        width = self.view.chart().plotArea().width()
        if self._bars is not None and self._trend and width > 0:
            self._bars.setBarWidth(min(0.8, MAX_COLUMN_PX / (width / len(self._trend))))

    def _describe(self, index: int) -> str:
        point, unit = self._trend[index], self._metric.unit if self._metric else None
        value = "Not logged" if point.value is None else with_unit(point.value, unit)
        text = (
            f"{self._name(point.day)}\n{value}\n"
            f"7-day average: {with_unit(point.average_7, unit)}\n"
            f"30-day average: {with_unit(point.average_30, unit)}"
        )
        target = self._target()
        return text if target is None else f"{text}\nTarget: {with_unit(target, unit)}"

    def set_metric_title(self, metric: MetricRead) -> None:
        self.title.setText(metric_title(metric))


def _lines(
    values: Sequence[Decimal | None], colour: str, *, dots: bool = False
) -> list[QAbstractSeries]:
    """One line for each run of days with a value, so that gaps are not drawn over."""
    runs: list[list[QPointF]] = []
    previous: Decimal | None = None
    for index, value in enumerate(values):
        if value is not None:
            if previous is None:
                runs.append([])
            runs[-1].append(QPointF(index, float(value)))
        previous = value
    lines: list[QAbstractSeries] = []
    for run in runs:
        line = QLineSeries()
        pen = QPen(QColor(colour), 2)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        line.setPen(pen)
        line.append(run)
        # One point makes no line, so mark it.
        line.setPointsVisible(dots or len(run) == 1)
        lines.append(line)
    return lines


class ShareBars(LabelledBars):
    """How often something happened, as bars out of a whole."""

    def _colour(self) -> str:
        return self._tokens.income
