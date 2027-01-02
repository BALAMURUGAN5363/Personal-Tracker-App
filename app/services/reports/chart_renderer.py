"""Draws report charts as PNG images, without Qt, so that a worker thread can do it.

Floats appear here only as positions on the drawing. Every figure in words comes from paise.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from decimal import Decimal
from io import BytesIO
from typing import TYPE_CHECKING, Any

from app.core.constants import MetricKey
from app.core.money_utils import format_compact
from app.labels import format_number
from app.schemas.health import TrendPoint
from app.schemas.reports import FinanceReport, HealthReport
from app.services.reports.tables import SENSITIVE_METRICS

if TYPE_CHECKING:
    from matplotlib.axes import Axes

# The light theme's chart colours, which were checked for colour-blind separation on white.
INCOME, EXPENSES = "#257de0", "#f47230"
NEEDS, WANTS, SAVINGS = "#257de0", "#f47230", "#1baf7a"
_TEXT, _MUTED, _GRID = "#1b2027", "#56616f", "#dce1e7"
WIDTH_IN, HEIGHT_IN = 7.1, 2.6
_MAX_LABELS = 8
_MAX_CATEGORIES = 8


@dataclass(frozen=True, slots=True)
class ChartImage:
    title: str
    png: bytes


def _render(title: str, draw: Callable[[Axes], None]) -> ChartImage:
    # Slow to import, and only needed for a PDF. Figure is used without pyplot, which is
    # not safe outside the main thread.
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure

    figure = Figure(figsize=(WIDTH_IN, HEIGHT_IN), dpi=200, layout="constrained")
    FigureCanvasAgg(figure)
    axes = figure.add_subplot()
    axes.tick_params(colors=_MUTED, labelsize=8, length=0)
    for side in ("top", "right", "left"):
        axes.spines[side].set_visible(False)
    axes.spines["bottom"].set_color(_GRID)
    axes.set_axisbelow(True)
    draw(axes)
    handles, _labels = axes.get_legend_handles_labels()
    if len(handles) > 1:
        figure.legend(
            loc="outside upper right",
            ncols=len(handles),
            frameon=False,
            fontsize=8,
            labelcolor=_TEXT,
        )
    image = BytesIO()
    figure.savefig(image, format="png")
    return ChartImage(title, image.getvalue())


def _label_times(axes: Axes, names: Sequence[str]) -> None:
    step = -(-len(names) // _MAX_LABELS) or 1
    places = range(0, len(names), step)
    axes.set_xticks(list(places), [names[place] for place in places])


def _rupee_axis(axis: Any) -> None:
    axis.set_major_formatter(lambda value, _position: format_compact(round(value)))


def finance_charts(report: FinanceReport) -> list[ChartImage]:
    """Only the charts that have something to show."""
    charts: list[ChartImage] = []
    data = report.data

    if any(p.income_minor or p.expenditure_minor for p in data.monthly):

        def income(axes: Axes) -> None:
            axes.grid(axis="y", color=_GRID, linewidth=0.6)
            _columns(
                axes,
                [f"{p.start:%b %y}" for p in data.monthly],
                [
                    ("Income", INCOME, [p.income_minor for p in data.monthly]),
                    ("Expenses", EXPENSES, [p.expenditure_minor for p in data.monthly]),
                ],
            )
            _rupee_axis(axes.yaxis)

        charts.append(_render("Income and expenses by month", income))

    if data.categories:
        rows = [(c.name, c.amount_minor) for c in data.categories]
        if len(rows) > _MAX_CATEGORIES:
            rest = rows[_MAX_CATEGORIES - 1 :]
            rows = rows[: _MAX_CATEGORIES - 1]
            rows.append((f"{len(rest)} others", sum(amount for _, amount in rest)))

        def categories(axes: Axes) -> None:
            bars = axes.barh(
                [name.replace("$", r"\$") for name, _ in rows],
                [amount for _, amount in rows],
                color=EXPENSES,
                height=0.6,
            )
            axes.invert_yaxis()
            axes.bar_label(
                bars, [format_compact(a) for _, a in rows], padding=4, fontsize=8, color=_TEXT
            )
            axes.xaxis.set_visible(False)
            axes.spines["bottom"].set_visible(False)
            axes.margins(x=0.12)

        charts.append(_render("Spending by category", categories))

        pattern = "%d %b" if data.trend_is_daily else "%b %y"

        def trend(axes: Axes) -> None:
            axes.grid(axis="y", color=_GRID, linewidth=0.6)
            spent = [p.expenditure_minor for p in data.trend]
            marker = "o" if len(spent) == 1 else None
            axes.plot(range(len(spent)), spent, color=EXPENSES, linewidth=1.6, marker=marker)
            axes.set_ylim(bottom=0)
            _label_times(axes, [f"{p.start:{pattern}}" for p in data.trend])
            _rupee_axis(axes.yaxis)

        charts.append(_render("Spending trend", trend))

    shares = [row for row in report.analysis if row.month is not None and row.income_minor]
    if shares:

        def allocation(axes: Axes) -> None:
            axes.grid(axis="y", color=_GRID, linewidth=0.6)
            _columns(
                axes,
                [f"{row.month:%b %y}" for row in shares],
                [
                    ("Needs", NEEDS, [row.needs_percent for row in shares]),
                    ("Wants", WANTS, [row.wants_percent for row in shares]),
                    ("Savings", SAVINGS, [row.savings_percent for row in shares]),
                ],
            )
            axes.axhline(0, color=_MUTED, linewidth=0.8)
            axes.yaxis.set_major_formatter(lambda value, _position: f"{value:g}%")

        charts.append(_render("Needs, wants and savings as a share of income", allocation))
    return charts


def _columns(
    axes: Axes, names: Sequence[str], groups: Sequence[tuple[str, str, Sequence[Any]]]
) -> None:
    # One or two months should not become two huge blocks.
    slot = min(0.8, 0.14 * len(names) * len(groups)) / len(groups)
    for number, (label, colour, values) in enumerate(groups):
        offset = (number - (len(groups) - 1) / 2) * slot
        axes.bar(
            [place + offset for place in range(len(names))],
            [float(value or 0) for value in values],
            width=slot * 0.92,
            color=colour,
            label=label,
        )
    axes.set_xlim(-0.5, len(names) - 0.5)
    _label_times(axes, names)


_HEALTH_CHARTS = (
    (MetricKey.SLEEP, "Sleep (hrs)"),
    (MetricKey.WATER, "Water (L)"),
    (MetricKey.STEPS, "Steps"),
    (MetricKey.WEIGHT, "Weight (kg)"),
    (MetricKey.MOOD, "Mood (1-5)"),
)


def health_charts(report: HealthReport) -> list[ChartImage]:
    charts = []
    for key, title in _HEALTH_CHARTS:
        points = report.trends.get(key, [])
        if report.options.hide_sensitive and key in SENSITIVE_METRICS:
            continue
        if any(point.value is not None for point in points):
            charts.append(_render(title, _trend(points)))
    return charts


def _trend(points: Sequence[TrendPoint]) -> Callable[[Axes], None]:
    def number(value: Decimal | None) -> float:
        # NaN leaves a gap on days without a value.
        return float("nan") if value is None else float(value)

    def draw(axes: Axes) -> None:
        axes.grid(axis="y", color=_GRID, linewidth=0.6)
        days = range(len(points))
        # A dot for each day, so that one between two gaps is still seen.
        axes.plot(
            days,
            [number(p.value) for p in points],
            color=INCOME,
            linewidth=1,
            marker="o",
            markersize=2.5,
            label="Each day",
        )
        axes.plot(
            days,
            [number(p.average_7) for p in points],
            color=EXPENSES,
            linewidth=1.6,
            label="7-day average",
        )
        _label_times(axes, [f"{p.day:%d %b}" for p in points])
        axes.yaxis.set_major_formatter(lambda value, _position: format_number(value))

    return draw
