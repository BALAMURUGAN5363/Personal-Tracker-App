"""Writes reports as printable PDFs with page numbers, tables and chart images."""

from __future__ import annotations

from dataclasses import replace
from io import BytesIO
from pathlib import Path
from typing import TYPE_CHECKING, Any
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import inch, mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import (
    CondPageBreak,
    Image,
    KeepTogether,
    LongTable,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    TableStyle,
)

from app import labels
from app.core.constants import APP_NAME, NOT_AVAILABLE
from app.core.money_utils import format_inr, format_percent
from app.schemas.reports import FinanceReport, HealthReport
from app.services.reports.chart_renderer import (
    HEIGHT_IN,
    WIDTH_IN,
    ChartImage,
    finance_charts,
    health_charts,
)
from app.services.reports.files import clean_text
from app.services.reports.tables import (
    Kind,
    Table,
    analysis_table,
    balances_table,
    budget_table,
    category_table,
    checks_table,
    comparison_tables,
    daily_table,
    finance_figures,
    finance_sheets,
    goals_table,
    habits_table,
    health_figures,
    health_months_table,
    income_table,
    period_text,
)

if TYPE_CHECKING:
    from reportlab.platypus import Flowable

_FONT, _BOLD = "PersonalPulse", "PersonalPulse-Bold"
_ACCENT = colors.HexColor("#0f7f73")
_MUTED = colors.HexColor("#56616f")
_LINE = colors.HexColor("#dce1e7")
_STRIPE = colors.HexColor("#f5f7f9")
_TOTAL = colors.HexColor("#dcf1ee")
_PAGE = landscape(A4)
_MARGIN = 14 * mm
_LEFT_KINDS = (Kind.TEXT, Kind.DATE, Kind.MONTH)


def _register_fonts() -> None:
    """The PDF built-in fonts have no ₹, so use the font that comes with Matplotlib."""
    if _FONT in pdfmetrics.getRegisteredFontNames():
        return
    import matplotlib

    fonts = Path(matplotlib.get_data_path()) / "fonts" / "ttf"
    pdfmetrics.registerFont(TTFont(_FONT, fonts / "DejaVuSans.ttf"))
    pdfmetrics.registerFont(TTFont(_BOLD, fonts / "DejaVuSans-Bold.ttf"))


class _NumberedCanvas(Canvas):
    """Adds "Page 2 of 5" once the number of pages is known."""

    footer = ""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._pages: list[dict[str, Any]] = []

    def showPage(self) -> None:
        self._pages.append(dict(self.__dict__))
        self._startPage()

    def save(self) -> None:
        for number, page in enumerate(self._pages, start=1):
            self.__dict__.update(page)
            self.setFont(_FONT, 7.5)
            self.setFillColor(_MUTED)
            self.drawString(_MARGIN, 8 * mm, self.footer)
            self.drawRightString(_PAGE[0] - _MARGIN, 8 * mm, f"Page {number} of {len(self._pages)}")
            super().showPage()
        super().save()


def _canvas(footer: str) -> type[_NumberedCanvas]:
    return type("_ReportCanvas", (_NumberedCanvas,), {"footer": footer})


class PDFExportService:
    def write(self, report: FinanceReport | HealthReport, path: Path) -> None:
        _register_fonts()
        period = period_text(report.options.period)
        if isinstance(report, FinanceReport):
            name = "Finance report"
            story = self._finance(report)
        else:
            name = "Health report"
            story = self._health(report)
        made = report.created_at
        title = [
            Paragraph(name, _style(18, _BOLD)),
            Paragraph(
                f"{period}. Made on {labels.format_date(made.date())} at {made:%H:%M}.",
                _style(9, colour=_MUTED),
            ),
            Spacer(1, 5 * mm),
        ]
        document = SimpleDocTemplate(
            str(path),
            pagesize=_PAGE,
            leftMargin=_MARGIN,
            rightMargin=_MARGIN,
            topMargin=_MARGIN,
            bottomMargin=16 * mm,
            title=f"{name}, {period}",
            author=APP_NAME,
        )
        document.build(title + story, canvasmaker=_canvas(f"{APP_NAME} · {name} · {period}"))

    @staticmethod
    def _finance(report: FinanceReport) -> list[Flowable]:
        summary = [finance_figures(report), income_table(report)]
        if not report.options.hide_sensitive:
            summary.append(balances_table(report))
        received = finance_sheets(report)[1].tables
        spent = finance_sheets(report)[2].tables
        story = _tables([*summary, checks_table(report.checks)])
        story += _charts(finance_charts(report))
        story += _tables(
            [
                category_table(report),
                budget_table(report),
                analysis_table(report),
                *comparison_tables(report),
                *received,
                *spent,
            ]
        )
        return story

    @staticmethod
    def _health(report: HealthReport) -> list[Flowable]:
        story = _tables([health_figures(report), checks_table(report.checks)])
        story += _charts(health_charts(report))
        story += _tables(
            [
                habits_table(report),
                goals_table(report),
                health_months_table(report),
                daily_table(report),
            ]
        )
        return story


def _style(
    size: float, font: str = _FONT, colour: colors.Color = colors.black, *, right: bool = False
) -> ParagraphStyle:
    return ParagraphStyle(
        f"{font}-{size}-{right}",
        fontName=font,
        fontSize=size,
        leading=size * 1.3,
        textColor=colour,
        alignment=TA_RIGHT if right else 0,
    )


def _text(value: Any, kind: Kind) -> str:
    if value is None:
        return NOT_AVAILABLE
    if isinstance(value, str):
        return clean_text(value)
    match kind:
        case Kind.MONEY:
            return format_inr(value)
        case Kind.DATE:
            return labels.format_date(value).replace(" ", "\u00a0")
        case Kind.MONTH:
            return f"{value:%b %Y}"
        case Kind.PERCENT:
            return format_percent(value)
        case Kind.NUMBER | Kind.COUNT:
            return labels.format_number(value)
    return str(value)


def _tables(tables: list[Table]) -> list[Flowable]:
    story: list[Flowable] = []
    for table in tables:
        # Keep a heading with the first few rows below it.
        story.append(CondPageBreak(38 * mm))
        story.append(Paragraph(escape(table.title), _style(12, _BOLD)))
        story.append(Spacer(1, 2 * mm))
        if table.rows:
            story.append(_grid(table))
        else:
            story.append(Paragraph(escape(table.empty_text), _style(9, colour=_MUTED)))
        if table.note:
            story.append(Spacer(1, 1.5 * mm))
            story.append(Paragraph(escape(table.note), _style(7.5, colour=_MUTED)))
        story.append(Spacer(1, 6 * mm))
    return story


def _without_empty_columns(table: Table) -> Table:
    """Leave out text columns with nothing in them, which gives the others more room."""
    used = [
        index
        for index, kind in enumerate(table.kinds)
        if index == 0 or kind is not Kind.TEXT or any(row[index] != "" for row in table.rows)
    ]
    return replace(
        table,
        headers=tuple(table.headers[i] for i in used),
        kinds=tuple(table.kinds[i] for i in used),
        widths=tuple(table.widths[i] for i in used),
        rows=[tuple(row[i] for i in used) for row in table.rows],
        total=None if table.total is None else tuple(table.total[i] for i in used),
    )


def _grid(table: Table) -> LongTable:
    table = _without_empty_columns(table)
    available = _PAGE[0] - 2 * _MARGIN
    # Many health columns need smaller text to fit across the page.
    size = 8.0 if len(table.headers) <= 9 else max(5.0, 8.0 - 0.35 * (len(table.headers) - 9))
    rights = [kind not in _LEFT_KINDS for kind in table.kinds]
    natural = [
        # A date cannot wrap, so it always gets the room it needs.
        width * size * (0.95 if kind is Kind.DATE else 0.72)
        for width, kind in zip(table.widths, table.kinds, strict=True)
    ]
    scale = min(1.0, available / sum(natural))

    def line(values: tuple[Any, ...], font: str, colour: colors.Color) -> list[Paragraph]:
        return [
            Paragraph(escape(_text(value, kind)), _style(size, font, colour, right=right))
            for value, kind, right in zip(values, table.kinds, rights, strict=True)
        ]

    body = [line(table.headers, _BOLD, colors.white)]
    body += [line(row, _FONT, colors.black) for row in table.rows]
    if table.total is not None:
        body.append(line(table.total, _BOLD, colors.black))
    grid = LongTable(
        body,
        colWidths=[width * scale for width in natural],
        repeatRows=1,
        hAlign="LEFT",
        # A long note may be taller than a page.
        splitInRow=1,
    )
    style: list[tuple[Any, ...]] = [
        ("BACKGROUND", (0, 0), (-1, 0), _ACCENT),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), (colors.white, _STRIPE)),
        ("LINEBELOW", (0, 1), (-1, -1), 0.4, _LINE),
        ("LEFTPADDING", (0, 0), (-1, -1), 3),
        ("RIGHTPADDING", (0, 0), (-1, -1), 3),
        ("TOPPADDING", (0, 0), (-1, -1), 2.2),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 2.2),
    ]
    for index in range(1, len(rights)):
        if rights[index - 1] and not rights[index]:
            # Otherwise a number would touch the text beside it.
            style.append(("LEFTPADDING", (index, 0), (index, -1), 10))
    if table.total is not None:
        style.append(("BACKGROUND", (0, -1), (-1, -1), _TOTAL))
    grid.setStyle(TableStyle(style))
    return grid


def _charts(images: list[ChartImage]) -> list[Flowable]:
    return [
        KeepTogether(
            [
                Paragraph(image.title, _style(12, _BOLD)),
                Spacer(1, 2 * mm),
                Image(BytesIO(image.png), WIDTH_IN * inch, HEIGHT_IN * inch, hAlign="LEFT"),
                Spacer(1, 5 * mm),
            ]
        )
        for image in images
    ]
