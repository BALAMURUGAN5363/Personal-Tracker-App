"""Reads, checks and saves imported files in the background."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QObject

from app.core.constants import BackupKind
from app.schemas.imports import FileLayout, ImportPreview, ImportRequest, ImportResult, SheetLayout
from app.services.system.backup_service import BackupService
from app.services.system.import_service import ImportService
from app.workers.base import Worker


class InspectWorker(Worker):
    """Succeeds with a :class:`FileLayout`."""

    def __init__(self, imports: ImportService, path: Path, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._imports = imports
        self._path = path

    def _work(self) -> FileLayout:
        self._report(10, "Opening the file")
        return self._imports.inspect(self._path)


class PreviewWorker(Worker):
    """Succeeds with an :class:`ImportPreview`. Saves nothing."""

    def __init__(
        self, imports: ImportService, request: ImportRequest, parent: QObject | None = None
    ) -> None:
        super().__init__(parent)
        self._imports = imports
        self._request = request

    def _work(self) -> ImportPreview:
        return self._imports.preview(self._request, progress=self._report)


class ImportWorker(Worker):
    """Backs up, then saves every new row or none. Succeeds with an :class:`ImportResult`."""

    def __init__(
        self,
        imports: ImportService,
        backups: BackupService,
        preview: ImportPreview,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._imports = imports
        self._backups = backups
        self._preview = preview

    def _work(self) -> ImportResult:
        self._report(0, "Backing up first")
        self._backups.create(BackupKind.BEFORE_IMPORT)
        return self._imports.commit(self._preview, progress=self._report)


class SheetWorker(Worker):
    """Reads one sheet again with its headings elsewhere. Succeeds with a ``SheetLayout``."""

    def __init__(
        self,
        imports: ImportService,
        path: Path,
        sheet: str,
        header_row: int,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._imports = imports
        self._path = path
        self._sheet = sheet
        self._header_row = header_row

    def _work(self) -> SheetLayout:
        return self._imports.sheet_layout(self._path, self._sheet, self._header_row)
