"""Gathers what a report shows, checks it against the dashboard, saves it and logs it."""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import date, datetime
from pathlib import Path
from typing import Protocol

from sqlalchemy.orm import Session, sessionmaker

from app.core.constants import (
    INFLOW_TYPES,
    ExportFormat,
    ExportStatus,
    Justification,
    MetricDataType,
    MetricKey,
    Necessity,
    ReportKind,
    TransactionStatus,
    TransactionType,
)
from app.core.date_utils import DateRange, add_months, days_in_month, month_range, previous_period
from app.core.exceptions import ReportError, ValidationError
from app.core.money_utils import percent_change, percent_of
from app.database.session import session_scope
from app.models import ExportHistory
from app.repositories.settings_repository import SettingsRepository
from app.schemas.finance import TransactionFilter, TransactionRead
from app.schemas.health import HealthEntryRead
from app.schemas.planning import AnalysisRow
from app.schemas.reports import (
    Check,
    ExportRecord,
    ExportResult,
    FinanceReport,
    HealthMonth,
    HealthReport,
    MonthFigures,
    ReportOptions,
)
from app.services.finance import FinanceServices
from app.services.health import HealthServices
from app.services.health.values import average_of, total_of
from app.services.reports.csv_exporter import CSVExportService
from app.services.reports.excel_exporter import ExcelExportService
from app.services.reports.files import free_path, save_whole
from app.services.reports.pdf_exporter import PDFExportService

logger = logging.getLogger(__name__)
type Progress = Callable[[int, str], None]
type Report = FinanceReport | HealthReport

EXPORT_FORMATS = (ExportFormat.XLSX, ExportFormat.PDF, ExportFormat.CSV)
MAX_MONTHS = 120
_ATTEMPTS = 3
_ALL_ROWS = 10**9


class Exporter(Protocol):
    def write(self, report: Report, path: Path) -> None: ...


def no_progress(_percent: int, _step: str) -> None:
    """For callers that do not show progress."""


class ReportService:
    def __init__(
        self, factory: sessionmaker[Session], finance: FinanceServices, health: HealthServices
    ) -> None:
        self._factory = factory
        self._finance = finance
        self._health = health
        self._exporters: dict[ExportFormat, Exporter] = {
            ExportFormat.XLSX: ExcelExportService(),
            ExportFormat.PDF: PDFExportService(),
            ExportFormat.CSV: CSVExportService(),
        }

    # --- Saving -----------------------------------------------------------------------

    def export(
        self,
        options: ReportOptions,
        export_format: ExportFormat,
        folder: Path,
        *,
        progress: Progress = no_progress,
    ) -> ExportResult:
        """Build a report and save it in ``folder`` under a name not yet used there.

        Each attempt is added to the export history, also one that fails.
        """
        if export_format not in self._exporters:
            raise ValidationError("Choose Excel, PDF or CSV", field="export_format")
        path = free_path(folder / file_name(options, export_format))
        try:
            progress(5, "Reading your data")
            report = self.build(options)
            progress(40, "Writing the file")
            exporter = self._exporters[export_format]
            size = save_whole(path, lambda part: exporter.write(report, part))
        except Exception as exc:
            self._log(options, export_format, path, None, str(exc) or type(exc).__name__)
            raise
        self._log(options, export_format, path, size, None)
        logger.info("Report saved: %s", path.name)
        progress(100, "Done")
        return ExportResult(path=path, size_bytes=size)

    def history(self, limit: int = 100) -> list[ExportRecord]:
        """Newest first."""
        with self._factory() as session:
            return [
                ExportRecord.model_validate(row)
                for row in SettingsRepository(session).exports(limit)
            ]

    def _log(
        self,
        options: ReportOptions,
        export_format: ExportFormat,
        path: Path,
        size: int | None,
        error: str | None,
    ) -> None:
        with session_scope(self._factory) as session:
            session.add(
                ExportHistory(
                    report_type=options.kind,
                    export_format=export_format,
                    period_start=options.period.start,
                    period_end=options.period.end,
                    file_path=str(path)[:500],
                    file_size_bytes=size,
                    status=ExportStatus.SUCCESS if error is None else ExportStatus.FAILED,
                    error_message=error,
                )
            )

    # --- Gathering --------------------------------------------------------------------

    def build(self, options: ReportOptions, *, today: date | None = None) -> Report:
        """A report whose rows add up to the dashboard's totals.

        The parts are read one after another, so an entry saved in between could make them
        differ. They are then read again.
        """
        if len(_months(options.period)) > MAX_MONTHS:
            raise ValidationError("Choose a period of 10 years or less", field="period")
        today = today or date.today()
        for _attempt in range(_ATTEMPTS):
            report: Report = (
                self._finance_report(options, today)
                if options.kind is ReportKind.FINANCE
                else self._health_report(options, today)
            )
            wrong = [check for check in report.checks if not check.agrees]
            if not wrong:
                return report
            logger.warning("Report totals differ: %s", ", ".join(check.name for check in wrong))
        raise ReportError(
            f"The report was not saved, because its rows do not add up to the dashboard for "
            f"{wrong[0].name}"
        )

    def _finance_report(self, options: ReportOptions, today: date) -> FinanceReport:
        period = options.period
        data = self._finance.cashflow.dashboard(period, today=today)
        found = self._finance.transactions.search(
            TransactionFilter(date_from=period.start, date_to=period.end), limit=_ALL_ROWS
        ).rows
        found.reverse()  # Oldest first.
        rows = [row for row in found if row.status is TransactionStatus.COMPLETED]
        income = [row for row in rows if row.transaction_type is TransactionType.INCOME]
        expenses = [row for row in rows if row.is_spending]
        credits = [row for row in rows if row.transaction_type is TransactionType.REFUND]
        months = _months(period)
        analysis, target = self._analysis(months)
        summary = data.summary

        def total(chosen: list[TransactionRead]) -> int:
            return sum(row.amount_minor for row in chosen)

        return FinanceReport(
            options=options,
            created_at=datetime.now(),
            data=data,
            income=income,
            credits=credits,
            expenses=expenses,
            transfers=[
                row
                for row in rows
                if not row.is_spending and row.transaction_type not in INFLOW_TYPES
            ],
            not_counted=len(found) - len(rows),
            budgets=[self._finance.budget.peek(month) for month in months if month <= today],
            analysis=analysis,
            target_bp=target,
            months=self._month_figures(months),
            comparison=self._finance.comparison.compare(
                period, previous_period(period), today=today
            ),
            checks=[
                Check(name="Income", dashboard=summary.income_minor, rows=total(income)),
                Check(
                    name="Expenditure", dashboard=summary.expenditure_minor, rows=total(expenses)
                ),
                Check(
                    name="Savings",
                    dashboard=summary.savings_minor,
                    rows=total(income) - total(expenses),
                ),
                Check(
                    name="Essential spending",
                    dashboard=summary.essential_minor,
                    rows=total([r for r in expenses if r.necessity is Necessity.ESSENTIAL]),
                ),
                Check(
                    name="Non-essential spending",
                    dashboard=summary.non_essential_minor,
                    rows=total([r for r in expenses if r.necessity is Necessity.NON_ESSENTIAL]),
                ),
                Check(
                    name="Unwanted spending",
                    dashboard=summary.unwanted_minor,
                    rows=total([r for r in expenses if r.justification is Justification.UNWANTED]),
                ),
                Check(
                    name="Refunds and other credits",
                    dashboard=summary.refunds_minor,
                    rows=total(credits),
                ),
                Check(
                    name="All categories",
                    dashboard=sum(category.amount_minor for category in data.categories),
                    rows=total(expenses),
                ),
            ],
        )

    def _analysis(self, months: list[date]) -> tuple[list[AnalysisRow], dict]:
        """The rows of the 50/30/20 analysis for these months, then their total."""
        rows: list[AnalysisRow] = []
        target = {}
        for year in dict.fromkeys(month.year for month in months):
            found = self._finance.budget.analysis(year)
            target = found.target_bp
            rows += [row for row in found.months if row.month in months]
        income = sum(row.income_minor for row in rows)
        needs = sum(row.needs_minor for row in rows)
        wants = sum(row.wants_minor for row in rows)
        savings = income - needs - wants
        total = AnalysisRow(
            month=None,
            income_minor=income,
            needs_minor=needs,
            wants_minor=wants,
            savings_minor=savings,
            needs_percent=percent_of(needs, income),
            wants_percent=percent_of(wants, income),
            savings_percent=percent_of(savings, income),
            outside_minor=sum(row.outside_minor for row in rows),
        )
        return [*rows, total], target

    def _month_figures(self, months: list[date]) -> list[MonthFigures]:
        before = add_months(months[0], -1)
        by_month = {}
        for year in dict.fromkeys(month.year for month in (before, *months)):
            for row in self._finance.comparison.year_summary(year).months:
                by_month[row.month] = row
        figures = []
        for month in months:
            row, previous = by_month[month], by_month[add_months(month, -1)]
            figures.append(
                MonthFigures(
                    month=month,
                    income_minor=row.income_minor,
                    expenditure_minor=row.expenditure_minor,
                    savings_minor=row.savings_minor,
                    expenditure_change=percent_change(
                        row.expenditure_minor, previous.expenditure_minor
                    ),
                )
            )
        return figures

    def _health_report(self, options: ReportOptions, today: date) -> HealthReport:
        period = options.period
        analytics = self._health.analytics
        summary = analytics.summary(period, today=today)
        entries = sorted(self._health.entries.entries(period), key=lambda entry: entry.entry_date)
        logged = {key for entry in entries for key in entry.values}
        metrics = [
            metric
            for metric in self._health.metrics.metrics()
            if metric.is_active or metric.metric_key in logged
        ]

        def numbers(key: MetricKey) -> list[float]:
            return [float(value) for entry in entries if (value := _number(entry, key)) is not None]

        def average(name: str, key: MetricKey, shown: object) -> Check:
            return Check(name=name, dashboard=shown, rows=average_of(numbers(key)), is_money=False)

        checks = [
            average("Average Sleep (hrs)", MetricKey.SLEEP, summary.average_sleep_hrs),
            average("Average Water (L)", MetricKey.WATER, summary.average_water_l),
            average("Average Daily Steps", MetricKey.STEPS, summary.average_daily_steps),
            Check(
                name="Total Steps",
                dashboard=summary.total_steps,
                rows=int(total_of(numbers(MetricKey.STEPS))),
                is_money=False,
            ),
            Check(
                name="Total Workout (min)",
                dashboard=summary.total_workout_min,
                rows=int(total_of(numbers(MetricKey.WORKOUT_MIN))),
                is_money=False,
            ),
            Check(
                name="Days logged", dashboard=summary.days_logged, rows=len(entries), is_money=False
            ),
        ]
        if not options.hide_sensitive:
            checks += [
                average("Average Weight (kg)", MetricKey.WEIGHT, summary.average_weight_kg),
                average(
                    "Average Calories Intake", MetricKey.CALORIES, summary.average_calories_intake
                ),
                average("Average Mood (1-5)", MetricKey.MOOD, summary.average_mood),
            ]
        return HealthReport(
            options=options,
            created_at=datetime.now(),
            summary=summary,
            metrics=metrics,
            entries=entries,
            trends={
                metric.metric_key: analytics.trend(metric.metric_key, period, today=today)
                for metric in metrics
                if metric.is_numeric and metric.data_type is not MetricDataType.BOOLEAN
            },
            habits=self._health.habits.consistency(period, today=today),
            goals=self._health.goals.goals(today=today),
            months=[
                HealthMonth(month=month, summary=analytics.summary(month_range(month), today=today))
                for month in _months(period)
            ],
            checks=checks,
        )


def _number(entry: HealthEntryRead, key: MetricKey) -> float | int | None:
    value = entry.values.get(key)
    return None if isinstance(value, str) else value


def _months(period: DateRange) -> list[date]:
    """The first day of every month that ``period`` touches."""
    months = [period.start.replace(day=1)]
    while (following := add_months(months[-1], 1)) <= period.end:
        months.append(following)
    return months


def period_name(period: DateRange) -> str:
    """For file names: ``2026``, ``2026-03``, ``2026-01_to_2026-03`` or exact dates."""
    start, end = period.start, period.end
    if start.day == 1 and end.day == days_in_month(end):
        if (start.year, start.month) == (end.year, end.month):
            return f"{start:%Y-%m}"
        if start.month == 1 and end == date(start.year, 12, 31):
            return f"{start:%Y}"
        return f"{start:%Y-%m}_to_{end:%Y-%m}"
    return f"{start}" if start == end else f"{start}_to_{end}"


def file_name(options: ReportOptions, export_format: ExportFormat) -> str:
    return f"{options.kind.capitalize()}_Report_{period_name(options.period)}.{export_format}"
