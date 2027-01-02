"""Saves reports and lists of problem rows in the background."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QObject

from app.core.constants import ExportFormat
from app.schemas.reports import ExportResult, ReportOptions
from app.services.reports import ReportService
from app.workers.base import Worker


class ReportWorker(Worker):
    """Succeeds with an :class:`ExportResult`."""

    def __init__(
        self,
        reports: ReportService,
        options: ReportOptions,
        export_format: ExportFormat,
        folder: Path,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._reports = reports
        self._options = options
        self._format = export_format
        self._folder = folder

    def _work(self) -> ExportResult:
        return self._reports.export(
            self._options, self._format, self._folder, progress=self._report
        )
