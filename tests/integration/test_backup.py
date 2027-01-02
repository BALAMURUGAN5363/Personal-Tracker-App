"""Backups, retention, restoring, preferences, the PIN and the change history."""

from __future__ import annotations

import shutil
import sqlite3
from contextlib import closing
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy.orm import Session, sessionmaker

from app.config import AppConfig
from app.core.constants import AuditAction, BackupKind
from app.core.exceptions import (
    BackupError,
    ConfirmationRequiredError,
    DatabaseError,
    PinError,
    ValidationError,
)
from app.repositories.settings_repository import SettingsRepository
from app.schemas.finance import TransactionFilter
from app.schemas.system import Preferences
from app.services.system import SystemServices, backup_service
from app.services.system.demo_data import add_demo_data
from tests.ledger import Ledger

NOON = datetime(2026, 3, 10, 12)


def titles(ledger: Ledger) -> list[str]:
    found = ledger.services.transactions.search(TransactionFilter(), limit=100).rows
    return sorted(row.title for row in found)


# --- Making ---------------------------------------------------------------------------


def test_backup_is_a_whole_copy(system: SystemServices, ledger: Ledger) -> None:
    ledger.spend(1_000, title="Before")
    steps: list[int] = []
    made = system.backups.create(progress=lambda percent, _step: steps.append(percent))
    assert steps[-1] == 100
    with closing(sqlite3.connect(made.path)) as copy:
        assert copy.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        assert copy.execute("PRAGMA journal_mode").fetchone() == ("delete",)
        assert copy.execute("SELECT title FROM finance_transactions").fetchall() == [("Before",)]
    assert [path.name for path in system.backups.folder.iterdir()] == [made.path.name]
    assert system.backups.backups() == [made]


def test_two_backups_in_one_second_are_both_kept(system: SystemServices) -> None:
    paths = {system.backups.create(now=NOON).path for _ in range(3)}
    assert len(paths) == 3
    assert {backup.path for backup in system.backups.backups()} == paths


def test_failed_backup_leaves_no_file(
    system: SystemServices, monkeypatch: pytest.MonkeyPatch
) -> None:
    def damaged(path: Path) -> None:
        raise BackupError("damaged")

    monkeypatch.setattr(backup_service, "check_integrity", damaged)
    with pytest.raises(BackupError):
        system.backups.create()
    assert list(system.backups.folder.iterdir()) == []


def test_one_automatic_backup_a_day(system: SystemServices) -> None:
    keep = Preferences()
    assert system.backups.run_automatic(keep, now=NOON) is not None
    assert system.backups.run_automatic(keep, now=NOON + timedelta(hours=3)) is None
    assert system.backups.run_automatic(keep, now=NOON + timedelta(days=1)) is not None
    off = Preferences(backup_daily=False)
    assert system.backups.run_automatic(off, now=NOON + timedelta(days=2)) is None


# --- Retention ------------------------------------------------------------------------


def _fake(system: SystemServices, moment: datetime, kind: BackupKind) -> Path:
    system.backups.folder.mkdir(parents=True, exist_ok=True)
    path = system.backups.folder / f"personalpulse_{moment:%Y%m%d_%H%M%S}_{kind}.db"
    path.write_bytes(b"x")
    return path


def test_retention_keeps_days_weeks_and_months(system: SystemServices) -> None:
    newest = datetime(2026, 3, 31, 9)
    made = {
        (newest - timedelta(days=n)).date(): _fake(
            system, newest - timedelta(days=n), BackupKind.AUTOMATIC
        )
        for n in range(90)
    }
    system.backups.prune(Preferences(keep_daily=3, keep_weekly=3, keep_monthly=3))
    kept = {day for day, path in made.items() if path.exists()}
    assert kept == {
        date(2026, 3, 31),
        date(2026, 3, 30),
        date(2026, 3, 29),  # The third day, and the newest of the week before.
        date(2026, 3, 22),
        date(2026, 2, 28),
        date(2026, 1, 31),
    }


def test_retention_never_removes_manual_backups_or_the_last_automatic_one(
    system: SystemServices,
) -> None:
    manual = _fake(system, NOON - timedelta(days=900), BackupKind.MANUAL)
    other = system.backups.folder / "my own copy.db"
    other.write_bytes(b"x")
    old = _fake(system, NOON - timedelta(days=1), BackupKind.AUTOMATIC)
    last = _fake(system, NOON, BackupKind.AUTOMATIC)
    safety = [_fake(system, NOON - timedelta(hours=n), BackupKind.BEFORE_IMPORT) for n in range(7)]
    system.backups.prune(Preferences(keep_daily=0, keep_weekly=0, keep_monthly=0))
    assert manual.exists()
    assert other.exists()
    assert last.exists()
    assert not old.exists()
    assert [path.exists() for path in safety] == [True] * 5 + [False] * 2


def test_deleting_a_backup_asks_first(system: SystemServices, config: AppConfig) -> None:
    made = system.backups.create()
    with pytest.raises(ConfirmationRequiredError):
        system.backups.delete(made.path)
    with pytest.raises(BackupError):
        system.backups.delete(config.database_path, confirmed=True)
    system.backups.delete(made.path, confirmed=True)
    assert system.backups.backups() == []


# --- Restoring ------------------------------------------------------------------------


def test_restore_brings_everything_back_and_keeps_a_safety_copy(
    system: SystemServices, ledger: Ledger
) -> None:
    ledger.spend(1_000, title="Old")
    made = system.backups.create()
    ledger.spend(2_000, title="New")
    with pytest.raises(ConfirmationRequiredError):
        system.backups.restore(made.path)
    assert titles(ledger) == ["New", "Old"]

    result = system.backups.restore(made.path, confirmed=True)
    assert titles(ledger) == ["Old"]
    system.backups.restore(result.safety_backup, confirmed=True)
    assert titles(ledger) == ["New", "Old"]
    ledger.spend(3_000, title="After")  # Still writable.
    assert titles(ledger) == ["After", "New", "Old"]


def test_restore_keeps_the_pin_of_now(system: SystemServices, ledger: Ledger) -> None:
    without = system.backups.create()
    system.settings.set_pin("2468")
    system.backups.restore(without.path, confirmed=True)
    system.settings.check_pin("2468")
    with_pin = system.backups.create()
    system.settings.remove_pin("2468")
    system.backups.restore(with_pin.path, confirmed=True)
    assert not system.settings.has_pin


def _spoil(path: Path, how: str) -> None:
    if how == "text":
        path.write_text("This is not a database, but it is long enough to look like a file.")
    elif how == "cut":
        path.write_bytes(path.read_bytes()[: path.stat().st_size // 2])
    else:
        with closing(sqlite3.connect(path)) as database:
            database.execute(
                "UPDATE alembic_version SET version_num = 'zzzz'"
                if how == "newer"
                else "DROP TABLE app_settings"
            )
            database.commit()


@pytest.mark.parametrize(
    ("how", "problem"),
    [
        ("text", "damaged or is not a database"),
        ("cut", "damaged"),
        ("newer", "newer version"),
        ("other", "not a PersonalPulse backup"),
    ],
)
def test_a_bad_backup_is_refused_before_anything_changes(
    system: SystemServices, ledger: Ledger, tmp_path: Path, how: str, problem: str
) -> None:
    ledger.spend(1_000, title="Mine")
    bad = Path(shutil.copy(system.backups.create().path, tmp_path / "bad.db"))
    _spoil(bad, how)
    before = len(system.backups.backups())
    with pytest.raises(BackupError, match=problem):
        system.backups.restore(bad, confirmed=True)
    assert titles(ledger) == ["Mine"]
    assert len(system.backups.backups()) == before


@pytest.mark.parametrize(
    "problem",
    [
        sqlite3.OperationalError("disk full"),
        DatabaseError("Migration would leave rows pointing at missing records"),
        RuntimeError("nobody thought of this"),
    ],
    ids=["database", "migration", "unexpected"],
)
def test_a_restore_that_fails_half_way_puts_the_data_back(
    system: SystemServices, ledger: Ledger, monkeypatch: pytest.MonkeyPatch, problem: Exception
) -> None:
    empty = system.backups.create()
    ledger.spend(1_000, title="Mine")
    real, calls = backup_service.run_migrations, []

    def fails_once(engine: object) -> None:
        calls.append(engine)
        if len(calls) == 1:
            raise problem
        real(engine)  # type: ignore[arg-type]

    monkeypatch.setattr(backup_service, "run_migrations", fails_once)
    with pytest.raises(BackupError, match="Nothing was changed"):
        system.backups.restore(empty.path, confirmed=True)
    assert titles(ledger) == ["Mine"]


# --- Preferences, PIN and history -----------------------------------------------------


def test_preferences_are_kept(system: SystemServices, factory: sessionmaker[Session]) -> None:
    settings = system.settings
    assert settings.preferences() == Preferences()
    settings.update(theme="light", keep_daily=14)
    assert settings.preferences() == Preferences(theme="light", keep_daily=14)
    with pytest.raises(ValidationError):
        settings.update(keep_daily=-1)
    with factory() as session:
        SettingsRepository(session).put("preferences", {"theme": "purple"})
        session.commit()
    assert settings.preferences() == Preferences()


@pytest.mark.parametrize("pin", ["", "123", "1234567890123", "12a4", "١٢٣٤"])
def test_pin_is_4_to_12_digits(system: SystemServices, pin: str) -> None:
    with pytest.raises(ValidationError, match="4 to 12 digits"):
        system.settings.set_pin(pin)
    assert not system.settings.has_pin


def test_pin_is_stored_only_as_a_salted_hash(
    system: SystemServices, factory: sessionmaker[Session]
) -> None:
    stored = []
    for _ in range(2):
        system.settings.set_pin("135790")
        with factory() as session:
            stored.append(SettingsRepository(session).value("app_pin"))
        system.settings.remove_pin("135790")
    assert stored[0]["hash"] != stored[1]["hash"]
    assert "135790" not in str(stored)
    log = system.settings.audit_log(entity_type="app_settings").rows
    assert [row.action for row in log] == [AuditAction.DELETE, AuditAction.CREATE] * 2
    assert all(row.changes == () for row in log)


def test_changing_the_pin_needs_the_current_one(system: SystemServices) -> None:
    system.settings.set_pin("1111")
    with pytest.raises(PinError):
        system.settings.set_pin("2222", current="0000")
    system.settings.set_pin("2222", current="1111")
    system.settings.check_pin("2222")
    with pytest.raises(PinError):
        system.settings.remove_pin("1111")


def test_wrong_tries_have_to_wait_longer_and_longer(system: SystemServices) -> None:
    settings, now = system.settings, datetime(2026, 3, 1, tzinfo=UTC)
    settings.set_pin("1111")
    for _ in range(4):
        with pytest.raises(PinError, match=r"^Wrong PIN$"):
            settings.check_pin("0000", now=now)
    with pytest.raises(PinError, match="30 seconds"):
        settings.check_pin("0000", now=now)
    with pytest.raises(PinError, match="Too many"):  # Also with the right one.
        settings.check_pin("1111", now=now + timedelta(seconds=29))
    now += timedelta(seconds=31)
    with pytest.raises(PinError, match="1 minute"):
        settings.check_pin("0000", now=now)
    settings.check_pin("1111", now=now + timedelta(minutes=2))
    with pytest.raises(PinError, match=r"^Wrong PIN$"):  # The count starts over.
        settings.check_pin("0000", now=now + timedelta(minutes=2))


def test_change_history_shows_what_was_different(system: SystemServices, ledger: Ledger) -> None:
    row = ledger.spend(1_250_00, title="Lamp")
    ledger.services.transactions.delete([row.id], confirmed=True)
    page = system.settings.audit_log(entity_type="finance_transactions")
    assert page.total_count == 2
    deleted, added = page.rows
    assert (deleted.action, added.action) == (AuditAction.DELETE, AuditAction.CREATE)
    assert added.name == "Lamp"
    amount = next(change for change in added.changes if change.field == "amount_minor")
    assert (amount.old, amount.new) == ("", "₹ 1,250.00")
    only_deleted = system.settings.audit_log(action=AuditAction.DELETE)
    assert [r.id for r in only_deleted.rows] == [deleted.id]
    second = system.settings.audit_log(entity_type="finance_transactions", offset=1, limit=1)
    assert [r.id for r in second.rows] == [added.id]


# --- Demo mode ------------------------------------------------------------------------


def test_demo_data_fills_only_an_empty_database(
    factory: sessionmaker[Session], ledger: Ledger
) -> None:
    today = date(2026, 3, 20)
    assert add_demo_data(factory, today=today)
    assert not add_demo_data(factory, today=today)
    rows = ledger.services.transactions.search(TransactionFilter(), limit=1_000).rows
    assert rows
    assert max(row.transaction_date for row in rows) <= today


def test_demo_mode_has_its_own_folder(config: AppConfig) -> None:
    demo = config.with_demo(True)
    assert demo.demo_mode
    assert demo.data_dir == config.data_dir / "demo"
    assert demo.with_demo(False) == config
    assert config.with_demo(False) is config
