"""Writes reports as Excel workbooks, with charts that Excel can edit."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any

from openpyxl import Workbook
from openpyxl.chart import BarChart, LineChart, Reference
from openpyxl.chart.axis import ChartLines
from openpyxl.chart.shapes import GraphicalProperties
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

from app.core.constants import NOT_AVAILABLE, MetricKey
from app.core.money_utils import from_minor
from app.schemas.reports import FinanceReport, HealthReport
from app.services.reports.chart_renderer import EXPENSES, INCOME, NEEDS, SAVINGS, WANTS
from app.services.reports.files import clean_text
from app.services.reports.tables import (
    Kind,
    Sheet,
    Table,
    finance_sheets,
    health_sheets,
    period_text,
)

# Lakh and crore grouping. Excel allows two conditions, so large deficits group by thousands.
_RUPEES = '[>=10000000]"₹ "##\\,##\\,##\\,##0.00;[>=100000]"₹ "##\\,##\\,##0.00;"₹ "##,##0.00'
_FORMATS = {
    Kind.DATE: "dd mmm yyyy",
    Kind.MONTH: "mmm yyyy",
    Kind.MONEY: _RUPEES,
    Kind.PERCENT: '0.0"%"',
    Kind.NUMBER: "#,##0.##",
    Kind.COUNT: "#,##0",
}
_HEADER = PatternFill("solid", fgColor="0F7F73")
_TOTAL = PatternFill("solid", fgColor="DCF1EE")
_MUTED = Font(color="56616F", italic=True)
_FIRST_TABLE_ROW = 4
_LEFT_KINDS = (Kind.TEXT, Kind.DATE, Kind.MONTH)


class ExcelExportService:
    def write(self, report: FinanceReport | HealthReport, path: Path) -> None:
        book = Workbook()
        book.remove(book.active)
        is_finance = isinstance(report, FinanceReport)
        sheets = finance_sheets(report) if is_finance else health_sheets(report)
        for sheet in sheets:
            self._write_sheet(book, sheet, period_text(report.options.period))
        if isinstance(report, FinanceReport):
            _finance_charts(book, report)
        else:
            _health_charts(book, report)
        book.save(path)

    @staticmethod
    def _write_sheet(book: Workbook, sheet: Sheet, period: str) -> None:
        page = book.create_sheet(sheet.name)
        _put(page, 1, 1, sheet.name.replace("_", " "), Kind.TEXT).font = Font(bold=True, size=14)
        _put(page, 2, 1, period, Kind.TEXT).font = _MUTED
        row = _FIRST_TABLE_ROW
        widths: dict[int, int] = {}
        for table in sheet.tables:
            for index, width in enumerate(table.widths, start=1):
                widths[index] = max(widths.get(index, 0), width)
            row = _write_table(page, table, row, titled=len(sheet.tables) > 1) + 2
        for index, width in widths.items():
            page.column_dimensions[get_column_letter(index)].width = width
        if len(sheet.tables) == 1:
            page.freeze_panes = page.cell(_FIRST_TABLE_ROW + 1, 1)
        _fit_page(page)
        page.sheet_view.showGridLines = False


def _fit_page(page: Worksheet) -> None:
    page.page_setup.orientation = "landscape"
    page.page_setup.fitToWidth, page.page_setup.fitToHeight = 1, 0
    page.sheet_properties.pageSetUpPr.fitToPage = True


def _put(page: Worksheet, row: int, column: int, value: Any, kind: Kind) -> Any:
    cell = page.cell(row, column)
    if value is None:
        value = NOT_AVAILABLE
    if isinstance(value, str):
        cell.value = clean_text(value)
        # Otherwise a description such as “=1+1” would become a formula.
        cell.data_type = "s"
        if kind is not Kind.TEXT:
            cell.alignment = Alignment(horizontal="right", vertical="top")
        return cell
    cell.value = from_minor(value) if kind is Kind.MONEY else value
    cell.number_format = _FORMATS.get(kind, "General")
    if kind is Kind.NUMBER and value == int(value):
        cell.number_format = "#,##0"
    return cell


def _write_table(page: Worksheet, table: Table, row: int, *, titled: bool) -> int:
    """Returns the last row used."""
    if titled:
        _put(page, row, 1, table.title, Kind.TEXT).font = Font(bold=True, size=12)
        row += 1
    for index, (header, kind) in enumerate(zip(table.headers, table.kinds, strict=True), start=1):
        cell = _put(page, row, index, header, Kind.TEXT)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = _HEADER
        is_left = kind in _LEFT_KINDS
        after_number = is_left and index > 1 and table.kinds[index - 2] not in _LEFT_KINDS
        cell.alignment = Alignment(
            horizontal="left" if is_left else "right",
            vertical="center",
            wrap_text=True,
            indent=1 if after_number else 0,
        )
    if not table.rows:
        row += 1
        _put(page, row, 1, table.empty_text, Kind.TEXT).font = _MUTED
    for values in table.rows:
        row += 1
        for index, (value, kind) in enumerate(zip(values, table.kinds, strict=True), start=1):
            cell = _put(page, row, index, value, kind)
            if kind is Kind.TEXT:
                after_number = index > 1 and table.kinds[index - 2] not in _LEFT_KINDS
                cell.alignment = Alignment(
                    vertical="top",
                    wrap_text=table.widths[index - 1] > 30,
                    horizontal="left",
                    indent=1 if after_number else 0,
                )
            elif kind in (Kind.DATE, Kind.MONTH):
                cell.alignment = Alignment(horizontal="left", vertical="top")
    if table.total is not None:
        row += 1
        for index, (value, kind) in enumerate(zip(table.total, table.kinds, strict=True), start=1):
            cell = _put(page, row, index, value, kind)
            cell.font, cell.fill = Font(bold=True), _TOTAL
    if table.note:
        row += 1
        _put(page, row, 1, table.note, Kind.TEXT).font = _MUTED
    return row


# --- Charts ---------------------------------------------------------------------------


def _style(chart: BarChart | LineChart, title: str, colours: list[str]) -> None:
    chart.title = title
    chart.height, chart.width = 8.5, 20
    chart.legend.position = "b"
    if len(colours) == 1:
        chart.legend = None
    for series, colour in zip(chart.series, colours, strict=True):
        fill = colour.removeprefix("#")
        if isinstance(chart, LineChart):
            series.graphicalProperties.line.solidFill = fill
            series.graphicalProperties.line.width = 22_000
            series.smooth = False
        else:
            series.graphicalProperties = GraphicalProperties(solidFill=fill)
    # Without this, newer versions of Excel hide both axes.
    chart.x_axis.delete = chart.y_axis.delete = False
    chart.y_axis.majorGridlines = ChartLines(spPr=GraphicalProperties(ln=None, solidFill=None))
    chart.y_axis.majorGridlines.spPr.ln = _thin_line()


def _thin_line() -> Any:
    from openpyxl.drawing.line import LineProperties

    return LineProperties(solidFill="DCE1E7", w=6_000)


def _chart_data(
    page: Worksheet, column: int, headers: list[str], rows: list[tuple[Any, ...]], kind: Kind
) -> tuple[Reference, Reference]:
    """Put a chart's figures on the sheet. Returns where the values and the labels are."""
    for index, header in enumerate(headers):
        _put(page, _FIRST_TABLE_ROW, column + index, header, Kind.TEXT).font = Font(bold=True)
        page.column_dimensions[get_column_letter(column + index)].width = 17
    for offset, values in enumerate(rows, start=1):
        for index, value in enumerate(values):
            cell_kind = Kind.TEXT if index == 0 else kind
            if value is not None:
                _put(page, _FIRST_TABLE_ROW + offset, column + index, value, cell_kind)
    last = _FIRST_TABLE_ROW + len(rows)
    return (
        Reference(
            page,
            min_col=column + 1,
            max_col=column + len(headers) - 1,
            min_row=_FIRST_TABLE_ROW,
            max_row=last,
        ),
        Reference(page, min_col=column, min_row=_FIRST_TABLE_ROW + 1, max_row=last),
    )


def _finance_charts(book: Workbook, report: FinanceReport) -> None:
    page = book.create_sheet("Charts")
    _put(page, 1, 1, "Charts", Kind.TEXT).font = Font(bold=True, size=14)
    _put(page, 2, 1, period_text(report.options.period), Kind.TEXT).font = _MUTED
    page.sheet_view.showGridLines = False
    _fit_page(page)
    data = report.data
    shares = [row for row in report.analysis if row.month is not None and row.income_minor]
    days = "%d %b" if data.trend_is_daily else "%b %Y"
    # The figures sit to the right of the charts, one block for each.
    drawn: list[tuple[str, list[str], list[tuple[Any, ...]], list[str], Kind, bool]] = []
    if any(p.income_minor or p.expenditure_minor for p in data.monthly):
        drawn.append(
            (
                "Income and expenses by month",
                ["Month", "Income", "Expenses"],
                [(f"{p.start:%b %Y}", p.income_minor, p.expenditure_minor) for p in data.monthly],
                [INCOME, EXPENSES],
                Kind.MONEY,
                False,
            )
        )
    if data.categories:
        drawn.append(
            (
                "Spending by category",
                ["Category", "Amount"],
                [(c.name, c.amount_minor) for c in data.categories],
                [EXPENSES],
                Kind.MONEY,
                False,
            )
        )
        drawn.append(
            (
                "Spending trend",
                ["Date", "Spent"],
                [(f"{p.start:{days}}", p.expenditure_minor) for p in data.trend],
                [EXPENSES],
                Kind.MONEY,
                True,
            )
        )
    if shares:
        drawn.append(
            (
                "Needs, wants and savings as a share of income",
                ["Month", "Needs %", "Wants %", "Savings %"],
                [
                    (f"{r.month:%b %Y}", r.needs_percent, r.wants_percent, r.savings_percent)
                    for r in shares
                ],
                [NEEDS, WANTS, SAVINGS],
                Kind.PERCENT,
                False,
            )
        )
    if not drawn:
        _put(page, _FIRST_TABLE_ROW, 1, "Nothing to draw in this period", Kind.TEXT).font = _MUTED
    column = 14
    for index, (title, headers, rows, colours, kind, is_line) in enumerate(drawn):
        values, names = _chart_data(page, column, headers, rows, kind)
        chart: BarChart | LineChart = LineChart() if is_line else BarChart()
        chart.add_data(values, titles_from_data=True)
        chart.set_categories(names)
        if isinstance(chart, BarChart):
            chart.gapWidth = 60
        _style(chart, title, colours)
        if is_line:
            chart.y_axis.scaling.min = 0
        chart.y_axis.number_format = '0"%"' if kind is Kind.PERCENT else '"₹ "#,##0'
        chart.x_axis.tickLblPos = "low"
        page.add_chart(chart, f"A{_FIRST_TABLE_ROW + index * 18}")
        column += len(headers) + 1


def _health_charts(book: Workbook, report: HealthReport) -> None:
    """A trend beside the sleep, water and steps records."""
    for name, key, title in (
        ("Sleep", MetricKey.SLEEP, "Sleep (hrs)"),
        ("Hydration", MetricKey.WATER, "Water (L)"),
        ("Physical_Activity", MetricKey.STEPS, "Steps"),
    ):
        points = [p for p in report.trends.get(key, ()) if p.value is not None]
        if len(points) < 2:
            continue
        page = book[name]
        column = page.max_column + 14
        rows: list[tuple[Any, ...]] = [
            (f"{p.day:%d %b}", _number(p.value), _number(p.average_7)) for p in points
        ]
        values, names = _chart_data(
            page, column, ["Date", "Each day", "7-day average"], rows, Kind.NUMBER
        )
        chart = LineChart()
        chart.add_data(values, titles_from_data=True)
        chart.set_categories(names)
        _style(chart, title, [INCOME, EXPENSES])
        page.add_chart(chart, f"{get_column_letter(page.max_column - 15)}{_FIRST_TABLE_ROW}")


def _number(value: Decimal | None) -> Decimal | None:
    return value
