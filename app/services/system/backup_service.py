"""Backs up and restores the database with SQLite's own online backup.

A backup is one file that is checked before it gets its final name, so every file with such a
name was whole when it was made.
"""

from __future__ import annotations

import logging
import re
import sqlite3
import threading
from collections.abc import Callable, Iterable
from contextlib import closing
from datetime import date, datetime
from pathlib import Path

from sqlalchemy import Engine

from app.config import AppConfig
from app.core.constants import BackupKind
from app.core.exceptions import BackupError, ConfirmationRequiredError
from app.database.engine import known_revisions, run_migrations
from app.database.seed_data import seed_defaults
from app.database.session import create_session_factory, session_scope
from app.repositories.settings_repository import SettingsRepository
from app.schemas.system import BackupRead, Preferences, RestoreResult
from app.services.system.settings_service import LOCK_KEYS

logger = logging.getLogger(__name__)
type Progress = Callable[[int, str], None]

_NAME = re.compile(rf"personalpulse_(\d{{8}}_\d{{6}})(?:_\d+)?_({'|'.join(BackupKind)})\.db")
_STAMP = "%Y%m%d_%H%M%S"
_PAGES_PER_STEP = 500
SAFETY_KINDS = frozenset({BackupKind.BEFORE_RESTORE, BackupKind.BEFORE_IMPORT})
SAFETY_KEPT = 5
_REQUIRED_TABLES = frozenset(
    {"alembic_version", "accounts", "finance_transactions", "health_entries", "app_settings"}
)


def _nothing(_percent: int, _step: str) -> None:
    """For callers that do not show progress."""


class BackupService:
    def __init__(self, config: AppConfig, engine: Engine) -> None:
        self._config = config
        self._engine = engine
        # Jobs run on several threads, and only one may make or restore a backup at a time.
        self._lock = threading.RLock()

    @property
    def folder(self) -> Path:
        return self._config.backups_dir

    def backups(self) -> list[BackupRead]:
        """Newest first. Files that the app did not name are left out."""
        found = []
        if self.folder.is_dir():
            for path in self.folder.iterdir():
                match = _NAME.fullmatch(path.name)
                if match and path.is_file():
                    found.append(
                        BackupRead(
                            path=path,
                            kind=BackupKind(match[2]),
                            created_at=datetime.strptime(match[1], _STAMP),
                            size_bytes=path.stat().st_size,
                        )
                    )
        return sorted(found, key=lambda backup: (backup.created_at, backup.path.name), reverse=True)

    # --- Making one -------------------------------------------------------------------

    def create(
        self,
        kind: BackupKind = BackupKind.MANUAL,
        *,
        now: datetime | None = None,
        progress: Progress = _nothing,
    ) -> BackupRead:
        """Copy the live database, check the copy, and only then give it its name."""
        with self._lock:
            return self._create(kind, (now or datetime.now()).replace(microsecond=0), progress)

    def _create(self, kind: BackupKind, now: datetime, progress: Progress) -> BackupRead:
        part = self.folder / ".unfinished-backup.part"
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            part.unlink(missing_ok=True)  # Left behind if the computer went off.
            progress(0, "Copying")
            _copy(self._config.database_path, part, progress)
            with closing(sqlite3.connect(part)) as copy:
                # One file, without the -wal file that the live database has beside it.
                copy.execute("PRAGMA journal_mode = DELETE")
            progress(90, "Checking the copy")
            check_integrity(part)
            path, number = self.folder / f"personalpulse_{now:{_STAMP}}_{kind}.db", 2
            while path.exists():
                path = self.folder / f"personalpulse_{now:{_STAMP}}_{number}_{kind}.db"
                number += 1
            part.rename(path)
        except (OSError, sqlite3.Error) as exc:
            raise BackupError(f"The backup could not be made: {exc}") from exc
        finally:
            part.unlink(missing_ok=True)
        logger.info("Backup made: %s", path.name)
        progress(100, "Done")
        return BackupRead(path=path, kind=kind, created_at=now, size_bytes=path.stat().st_size)

    def run_automatic(
        self,
        preferences: Preferences,
        *,
        now: datetime | None = None,
        progress: Progress = _nothing,
    ) -> BackupRead | None:
        """Make the day's backup if it has none yet, then remove the ones past keeping."""
        now = now or datetime.now()
        if not preferences.backup_daily:
            return None
        if any(
            b.kind is BackupKind.AUTOMATIC and b.created_at.date() == now.date()
            for b in self.backups()
        ):
            return None
        made = self.create(BackupKind.AUTOMATIC, now=now, progress=progress)
        self.prune(preferences)
        return made

    def prune(self, preferences: Preferences) -> list[Path]:
        """Delete automatic backups past keeping and old safety ones. Never manual ones."""
        backups = self.backups()
        automatic = [b for b in backups if b.kind is BackupKind.AUTOMATIC]
        keep = kept_backups(automatic, preferences)
        safety = [b for b in backups if b.kind in SAFETY_KINDS]
        keep |= {b.path for b in safety[:SAFETY_KEPT]}
        removed = []
        for backup in (*automatic, *safety):
            if backup.path not in keep:
                try:
                    backup.path.unlink()
                    removed.append(backup.path)
                    logger.info("Old backup removed: %s", backup.path.name)
                except OSError:
                    logger.warning("Could not delete the old backup %s", backup.path.name)
        return removed

    def delete(self, path: Path, *, confirmed: bool = False) -> None:
        if path not in {backup.path for backup in self.backups()}:
            raise BackupError("That backup no longer exists")
        if not confirmed:
            raise ConfirmationRequiredError(f"Delete the backup {path.name}?")
        try:
            path.unlink()
        except OSError as exc:
            raise BackupError(f"The backup could not be deleted: {exc}") from exc
        logger.info("Backup deleted: %s", path.name)

    # --- Restoring --------------------------------------------------------------------

    def restore(
        self, path: Path, *, confirmed: bool = False, progress: Progress = _nothing
    ) -> RestoreResult:
        """Replace everything with a backup, after backing up what is there now.

        If anything goes wrong on the way, the data of before is put back. The PIN stays as
        it is now.
        """
        check_backup(path)
        with self._lock:
            return self._restore(path, confirmed, progress)

    def _restore(self, path: Path, confirmed: bool, progress: Progress) -> RestoreResult:
        if not confirmed:
            raise ConfirmationRequiredError(
                "Replace everything in the app with this backup? What is there now is backed "
                "up first."
            )
        progress(5, "Backing up what is there now")
        safety = self.create(BackupKind.BEFORE_RESTORE)
        lock = self._lock_settings()
        try:
            progress(30, "Restoring")
            self._replace_with(path, lock)
            progress(90, "Checking")
            check_integrity(self._config.database_path)
        except Exception as exc:  # Whatever it was, the data must not stay half replaced.
            logger.exception("Restore failed, so the earlier data is put back")
            try:
                self._replace_with(safety.path, lock)
            except Exception as worse:
                logger.exception("The earlier data could not be put back")
                raise BackupError(
                    f"The restore failed, and the earlier data could not be put back. It is "
                    f"safe in {safety.path}"
                ) from worse
            raise BackupError(f"Nothing was changed, because the restore failed: {exc}") from exc
        logger.info("Restored %s", path.name)
        progress(100, "Done")
        return RestoreResult(restored=path, safety_backup=safety.path)

    def _replace_with(self, source: Path, lock: dict[str, object]) -> None:
        self._engine.dispose()  # Idle connections would hold the old contents.
        _copy(source, self._config.database_path)
        # An older backup lacks later tables and default rows.
        run_migrations(self._engine)
        with session_scope(create_session_factory(self._engine)) as session:
            seed_defaults(session)
            repository = SettingsRepository(session)
            for key in LOCK_KEYS:
                repository.remove(key)
            session.flush()
            for key, value in lock.items():
                repository.put(key, value)

    def _lock_settings(self) -> dict[str, object]:
        with create_session_factory(self._engine)() as session:
            repository = SettingsRepository(session)
            found = {key: repository.value(key) for key in LOCK_KEYS}
        return {key: value for key, value in found.items() if value is not None}


def _copy(source: Path, target: Path, progress: Progress = _nothing) -> None:
    def report(_status: int, remaining: int, total: int) -> None:
        if total:
            progress(90 * (total - remaining) // total, "Copying")

    with (
        closing(sqlite3.connect(f"{source.resolve().as_uri()}?mode=ro", uri=True)) as old,
        closing(sqlite3.connect(target, timeout=10)) as new,
    ):
        old.backup(new, pages=_PAGES_PER_STEP, progress=report)


def check_integrity(path: Path) -> None:
    """Raise ``BackupError`` unless SQLite finds the whole file sound."""
    try:
        with closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)) as database:
            result = [row[0] for row in database.execute("PRAGMA integrity_check")]
            broken = database.execute("PRAGMA foreign_key_check").fetchone()
    except sqlite3.Error as exc:
        raise BackupError(f"{path.name} is damaged or is not a database: {exc}") from exc
    if result != ["ok"]:
        raise BackupError(f"{path.name} is damaged: {result[0]}")
    if broken is not None:
        raise BackupError(f"{path.name} has records in {broken[0]} that point to nothing")


def check_backup(path: Path) -> None:
    """Also require a PersonalPulse database that this version can read."""
    if not path.is_file():
        raise BackupError(f"{path} does not exist")
    check_integrity(path)
    with closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)) as database:
        tables = {row[0] for row in database.execute("SELECT name FROM sqlite_master")}
        if not tables >= _REQUIRED_TABLES:
            raise BackupError(f"{path.name} is not a PersonalPulse backup")
        versions = [row[0] for row in database.execute("SELECT version_num FROM alembic_version")]
    if len(versions) != 1 or versions[0] not in known_revisions():
        raise BackupError(f"{path.name} was made by a newer version of the app")


def kept_backups(backups: Iterable[BackupRead], preferences: Preferences) -> set[Path]:
    """The newest backup of each of the latest days, weeks and months that have one.

    One backup can count for all three. The newest of all is always kept.
    """
    newest_first = sorted(backups, key=lambda backup: backup.created_at, reverse=True)
    keep = {backup.path for backup in newest_first[:1]}
    spans: tuple[tuple[int, Callable[[date], object]], ...] = (
        (preferences.keep_daily, lambda day: day),
        (preferences.keep_weekly, lambda day: day.isocalendar()[:2]),
        (preferences.keep_monthly, lambda day: (day.year, day.month)),
    )
    for wanted, span_of in spans:
        seen: set[object] = set()
        for backup in newest_first:
            span = span_of(backup.created_at.date())
            if span not in seen:
                if len(seen) >= wanted:
                    break
                seen.add(span)
                keep.add(backup.path)
    return keep
