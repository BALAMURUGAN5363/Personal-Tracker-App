"""Reports: totals against the database, every format, empty periods and the history."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest
from openpyxl import load_workbook
from pypdf import PdfReader
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.constants import (
    ExportFormat,
    ExportStatus,
    Justification,
    Necessity,
    ReportKind,
    SystemCategory,
    TransactionType,
)
from app.core.date_utils import DateRange
from app.core.exceptions import ReportError, ValidationError
from app.models import FinanceTransaction
from app.schemas.reports import Check, FinanceReport, HealthReport, ReportOptions
from app.services.health import HealthServices
from app.services.reports import ReportService
from app.services.reports.report_service import file_name
from app.services.system import SystemServices
from tests.ledger import APRIL, MARCH, Ledger
from tests.wellness import log

FINANCE_SHEETS = [
    "Summary",
    "Income",
    "Expenses",
    "Essential_Expenses",
    "NonEssential_Expenses",
    "Unwanted_Expenses",
    "Budget_Allocation",
    "50_30_20_Analysis",
    "Category_Analysis",
    "Monthly_Comparison",
    "Charts",
]
HEALTH_SHEETS = [
    "Summary",
    "Daily_Records",
    "Sleep",
    "Hydration",
    "Physical_Activity",
    "Lifestyle",
    "Goals",
    "Habit_Analysis",
    "Monthly_Comparison",
]
FORMATS = (ExportFormat.XLSX, ExportFormat.PDF, ExportFormat.CSV)
NOTHING = DateRange(date(2020, 5, 1), date(2020, 5, 31))
ONE_DAY = DateRange(date(2026, 3, 10), date(2026, 3, 10))


def options(kind: ReportKind = ReportKind.FINANCE, **extra: object) -> ReportOptions:
    return ReportOptions(kind=kind, **{"period": MARCH, **extra})


@pytest.fixture
def busy_month(ledger: Ledger) -> Ledger:
    """March has every kind of entry, and both months beside it have some too."""
    groceries = ledger.category("Groceries")
    ledger.open_with(5_000_00, ledger.sbi)
    ledger.receive(40_000_00, envelope_id=ledger.family)
    ledger.receive(300_00, SystemCategory.REFUND, on=date(2026, 3, 4))
    ledger.spend(
        1_234_56,
        envelope_id=ledger.family,
        title="Weekly shop",
        merchant="Corner Shop",
        category_id=groceries,
        necessity=Necessity.ESSENTIAL,
        notes="Private remark",
    )
    ledger.spend(
        999_99,
        account=ledger.card,
        title="Gadget",
        necessity=Necessity.NON_ESSENTIAL,
        justification=Justification.UNWANTED,
    )
    ledger.move(2_000_00, ledger.icici, ledger.sbi)
    ledger.spend(50_00, on=date(2026, 2, 28), title="February")
    ledger.spend(60_00, on=date(2026, 4, 1), title="April")
    return ledger


def stored_total(
    factory: sessionmaker[Session], *kinds: TransactionType, period: DateRange = MARCH
) -> int:
    with factory() as session:
        return (
            session.scalar(
                select(func.sum(FinanceTransaction.amount_minor)).where(
                    FinanceTransaction.transaction_type.in_(kinds),
                    FinanceTransaction.transaction_date.between(period.start, period.end),
                )
            )
            or 0
        )


# --- Totals ---------------------------------------------------------------------------


def test_finance_report_adds_up_to_the_database(
    system: SystemServices, factory: sessionmaker[Session], busy_month: Ledger
) -> None:
    report = system.reports.build(options())
    assert isinstance(report, FinanceReport)
    spent = stored_total(factory, TransactionType.EXPENSE, TransactionType.CREDIT_CARD_SPEND)
    assert spent == 2_234_55
    assert report.data.summary.expenditure_minor == spent
    assert sum(row.amount_minor for row in report.expenses) == spent
    assert sum(row.amount_minor for row in report.income) == stored_total(
        factory, TransactionType.INCOME
    )
    assert sum(row.amount_minor for row in report.credits) == 300_00
    assert all(check.agrees for check in report.checks)


def test_excel_figures_match_the_database(
    system: SystemServices, factory: sessionmaker[Session], busy_month: Ledger, tmp_path: Path
) -> None:
    saved = system.reports.export(options(), ExportFormat.XLSX, tmp_path)
    book = load_workbook(saved.path)
    assert book.sheetnames == FINANCE_SHEETS
    spent = stored_total(factory, TransactionType.EXPENSE, TransactionType.CREDIT_CARD_SPEND)
    summary = {row[0]: row[1] for row in book["Summary"].iter_rows(values_only=True)}
    assert round(summary["Expenditure"] * 100) == spent
    total = next(r for r in book["Expenses"].iter_rows(values_only=True) if r[0] == "Total")
    assert round(next(v for v in total[1:] if isinstance(v, (int, float))) * 100) == spent
    assert book["Charts"]._charts


def test_each_expense_sheet_has_only_its_own_rows(
    system: SystemServices, busy_month: Ledger, tmp_path: Path
) -> None:
    saved = system.reports.export(options(), ExportFormat.XLSX, tmp_path)
    book = load_workbook(saved.path)

    def titles(sheet: str) -> set[str]:
        cells = {c for row in book[sheet].iter_rows(values_only=True) for c in row}
        return cells & {"Weekly shop", "Gadget", "February", "April"}

    assert titles("Expenses") == {"Weekly shop", "Gadget"}
    assert titles("Essential_Expenses") == {"Weekly shop"}
    assert titles("NonEssential_Expenses") == {"Gadget"}
    assert titles("Unwanted_Expenses") == {"Gadget"}


def test_health_report_adds_up_to_the_dashboard(
    system: SystemServices, health: HealthServices, tmp_path: Path
) -> None:
    log(health, 1, steps=8_000, sleep_hrs=7.5, water_l=2)
    log(health, 2, steps=9_001, weight_kg=70.2, notes="Long walk")
    report = system.reports.build(options(ReportKind.HEALTH))
    assert isinstance(report, HealthReport)
    summary = health.analytics.summary(MARCH)
    assert summary.total_steps == sum(int(e.values.get("steps", 0)) for e in report.entries)
    assert all(check.agrees for check in report.checks)
    saved = system.reports.export(options(ReportKind.HEALTH), ExportFormat.XLSX, tmp_path)
    book = load_workbook(saved.path)
    assert book.sheetnames == HEALTH_SHEETS
    figures = {row[0]: row[1] for row in book["Summary"].iter_rows(values_only=True)}
    assert figures["Total Steps"] == 17_001


def test_a_report_that_does_not_add_up_is_not_saved(
    system: SystemServices, busy_month: Ledger, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(Check, "agrees", property(lambda _self: False))
    with pytest.raises(ReportError, match="do not add up"):
        system.reports.export(options(), ExportFormat.PDF, tmp_path)
    assert list(tmp_path.glob("*.pdf")) == []
    (record,) = system.reports.history()
    assert record.status is ExportStatus.FAILED
    assert "do not add up" in (record.error_message or "")


# --- Empty, short and awkward ---------------------------------------------------------


@pytest.mark.parametrize("kind", ReportKind)
@pytest.mark.parametrize("period", [NOTHING, ONE_DAY], ids=["empty", "one day"])
def test_empty_and_single_day_reports(
    system: SystemServices,
    busy_month: Ledger,
    health: HealthServices,
    tmp_path: Path,
    kind: ReportKind,
    period: DateRange,
) -> None:
    log(health, 10, steps=5_000)
    for export_format in FORMATS:
        saved = system.reports.export(options(kind, period=period), export_format, tmp_path)
        assert saved.path.stat().st_size == saved.size_bytes > 0
    (pdf,) = tmp_path.glob("*.pdf")
    text = "".join(page.extract_text() for page in PdfReader(pdf).pages)
    assert "N/A" in text
    assert "None" not in text.replace("None in this period", "")


def test_pdf_pages_are_numbered_and_hold_charts(
    system: SystemServices, busy_month: Ledger, tmp_path: Path
) -> None:
    for day in range(1, 29):
        busy_month.spend(10_00, on=date(2026, 3, day), title=f"Entry {day}", notes="x " * 1_000)
    saved = system.reports.export(options(), ExportFormat.PDF, tmp_path)
    pages = PdfReader(saved.path).pages
    assert len(pages) > 3
    for number, page in enumerate(pages, start=1):
        assert f"Page {number} of {len(pages)}" in page.extract_text()
    assert sum(len(page.images) for page in pages) >= 3
    assert "₹" in pages[0].extract_text()


def _all_text(path: Path) -> str:
    if path.suffix == ".pdf":
        return "".join(page.extract_text() for page in PdfReader(path).pages)
    if path.suffix == ".csv":
        return path.read_text(encoding="utf-8-sig")
    return " ".join(
        str(value)
        for sheet in load_workbook(path)
        for row in sheet.iter_rows(values_only=True)
        for value in row
        if value is not None
    )


@pytest.mark.parametrize("export_format", FORMATS)
def test_notes_and_sensitive_fields_can_be_left_out(
    system: SystemServices, busy_month: Ledger, tmp_path: Path, export_format: ExportFormat
) -> None:
    full = _all_text(system.reports.export(options(), export_format, tmp_path).path)
    private = options(include_notes=False, hide_sensitive=True)
    short = _all_text(system.reports.export(private, export_format, tmp_path).path)
    for secret in ("remark", "Corner", "ICICI"):
        assert secret in full
        assert secret not in short
    assert "Weekly shop" in short


@pytest.mark.parametrize("export_format", FORMATS)
def test_sensitive_health_fields_can_be_left_out(
    system: SystemServices, health: HealthServices, tmp_path: Path, export_format: ExportFormat
) -> None:
    log(health, 1, weight_kg=71.3, steps=100, mood=4)
    full = _all_text(
        system.reports.export(options(ReportKind.HEALTH), export_format, tmp_path).path
    )
    assert "71.3" in full
    private = options(ReportKind.HEALTH, hide_sensitive=True)
    short = _all_text(system.reports.export(private, export_format, tmp_path).path)
    for secret in ("71.3", "Weight", "Mood", "Calories", "Stress"):
        assert secret not in short


def test_text_that_looks_like_a_formula_stays_text(
    system: SystemServices, ledger: Ledger, tmp_path: Path
) -> None:
    ledger.spend(10_00, title="=HYPERLINK(1)")
    saved = system.reports.export(options(), ExportFormat.XLSX, tmp_path)
    cells = [c for row in load_workbook(saved.path)["Expenses"].iter_rows() for c in row]
    (cell,) = [c for c in cells if c.value == "=HYPERLINK(1)"]
    assert cell.data_type == "s" or cell.quotePrefix
    saved = system.reports.export(options(), ExportFormat.CSV, tmp_path)
    assert "'=HYPERLINK(1)" in saved.path.read_text(encoding="utf-8-sig")


# --- Files and history ----------------------------------------------------------------


def test_every_export_is_logged_and_replaces_nothing(
    system: SystemServices, ledger: Ledger, tmp_path: Path
) -> None:
    names = [
        system.reports.export(options(), ExportFormat.CSV, tmp_path).path.name for _ in range(2)
    ]
    assert names == ["Finance_Report_2026-03.csv", "Finance_Report_2026-03 (2).csv"]
    newest, oldest = system.reports.history()
    assert Path(newest.file_path).name == names[1]
    assert (oldest.report_type, oldest.export_format) == ("finance", ExportFormat.CSV)
    assert (oldest.period_start, oldest.period_end) == (MARCH.start, MARCH.end)
    assert oldest.status is ExportStatus.SUCCESS
    assert oldest.file_size_bytes == (tmp_path / names[0]).stat().st_size


def test_a_folder_that_cannot_be_used(
    system: SystemServices, ledger: Ledger, tmp_path: Path
) -> None:
    blocked = tmp_path / "file"
    blocked.write_text("in the way")
    with pytest.raises(ReportError, match="Could not save"):
        system.reports.export(options(), ExportFormat.XLSX, blocked)
    assert system.reports.history()[0].status is ExportStatus.FAILED


def test_zip_and_very_long_periods_are_refused(system: SystemServices, tmp_path: Path) -> None:
    with pytest.raises(ValidationError, match="Excel, PDF or CSV"):
        system.reports.export(options(), ExportFormat.ZIP, tmp_path)
    long = DateRange(date(2000, 1, 1), date(2026, 1, 1))
    reports: ReportService = system.reports
    with pytest.raises(ValidationError, match="10 years"):
        reports.build(options(period=long))


@pytest.mark.parametrize(
    ("start", "end", "name"),
    [
        (MARCH.start, MARCH.end, "2026-03"),
        (MARCH.start, APRIL.end, "2026-03_to_2026-04"),
        (date(2026, 1, 1), date(2026, 12, 31), "2026"),
        (date(2026, 3, 10), date(2026, 3, 10), "2026-03-10"),
        (date(2026, 3, 2), date(2026, 3, 9), "2026-03-02_to_2026-03-09"),
    ],
)
def test_file_names(start: date, end: date, name: str) -> None:
    chosen = options(period=DateRange(start, end))
    assert file_name(chosen, ExportFormat.PDF) == f"Finance_Report_{name}.pdf"
