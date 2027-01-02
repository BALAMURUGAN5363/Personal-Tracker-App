"""Makes and restores backups in the background."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QObject

from app.schemas.system import BackupRead, Preferences, RestoreResult
from app.services.system.backup_service import BackupService
from app.workers.base import Worker


class BackupWorker(Worker):
    """Makes a backup because the user asked. Succeeds with a :class:`BackupRead`."""

    def __init__(self, backups: BackupService, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._backups = backups

    def _work(self) -> BackupRead:
        return self._backups.create(progress=self._report)


class AutomaticBackupWorker(Worker):
    """Makes the day's backup if it is missing. Succeeds with a ``BackupRead`` or ``None``."""

    def __init__(
        self, backups: BackupService, preferences: Preferences, parent: QObject | None = None
    ) -> None:
        super().__init__(parent)
        self._backups = backups
        self._preferences = preferences

    def _work(self) -> BackupRead | None:
        return self._backups.run_automatic(self._preferences, progress=self._report)


class RestoreWorker(Worker):
    """Replaces the data with a backup the user confirmed."""

    def __init__(self, backups: BackupService, path: Path, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._backups = backups
        self._path = path

    def _work(self) -> RestoreResult:
        return self._backups.restore(self._path, confirmed=True, progress=self._report)
