"""The Reports and Settings sections, their background jobs, and the PIN lock."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from threading import get_ident

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from app.config import AppConfig
from app.core.constants import BackupKind, ExportFormat, ImportKind, RowState
from app.main import main
from app.schemas.finance import TransactionFilter
from app.services.finance import FinanceServices
from app.services.health import HealthServices
from app.services.system import SystemServices
from app.ui.components.job_panel import JobPanel
from app.ui.main_window import MainWindow
from app.ui.navigation import Section
from app.ui.pages import backup_view
from app.ui.theme_manager import Theme, ThemeManager
from app.workers.base import Worker
from tests.ledger import MARCH, Ledger
from tests.ui.windows import destroy, wait_until
from tests.workbooks import csv_file, finance_workbook

EXPORT, IMPORT = range(2)
GENERAL, BACKUP, HISTORY = range(3)


@pytest.fixture
def window(
    qt_app: QApplication, finance: FinanceServices, health: HealthServices, system: SystemServices
) -> Iterator[MainWindow]:
    window = MainWindow(ThemeManager(qt_app), finance, health, system)
    window.show()
    yield window
    destroy(window)


def finish(job: JobPanel) -> None:
    wait_until(lambda: not job.is_busy)


def count(ledger: Ledger) -> int:
    return len(ledger.services.transactions.search(TransactionFilter(), limit=1_000).rows)


# --- Workers --------------------------------------------------------------------------


class _Job(Worker):
    def __init__(self, error: Exception | None = None) -> None:
        super().__init__()
        self.error = error

    def _work(self) -> int:
        self._report(50, "Half way")
        if self.error:
            raise self.error
        return get_ident()


def test_a_job_runs_on_its_own_thread_and_answers_on_the_windows(qt_app: QApplication) -> None:
    panel, seen = JobPanel(), []
    assert panel.run(_Job(), lambda result: seen.append((result, get_ident())))
    assert not panel.run(_Job(), seen.append)  # One at a time.
    finish(panel)
    ((worked_on, answered_on),) = seen
    assert answered_on == get_ident() != worked_on
    assert not panel.isVisible()


def test_an_unexpected_error_does_not_show_its_details(qt_app: QApplication) -> None:
    panel, messages = JobPanel(), []
    panel.failed.connect(messages.append)
    panel.run(_Job(RuntimeError("secret detail")), lambda _result: None)
    finish(panel)
    assert messages == ["Something went wrong. The details are in the log file."]


def test_closing_the_window_waits_for_a_backup(window: MainWindow, system: SystemServices) -> None:
    window.start_automatic_backups()
    window.close()
    assert [b.kind for b in system.backups.backups()] == [BackupKind.AUTOMATIC]


# --- Reports --------------------------------------------------------------------------


def test_saving_a_report(window: MainWindow, ledger: Ledger, config: AppConfig) -> None:
    ledger.spend(1_000)
    window.navigate_to(Section.REPORTS)
    page = window.reports_page
    page.exports.date_filter.set_custom(MARCH)
    page.exports.format.set_value(ExportFormat.PDF)
    page.exports.export()
    assert not page.exports.save_button.isEnabled()
    finish(page.exports.job)
    assert page.exports.save_button.isEnabled()
    assert (config.exports_dir / "Finance_Report_2026-03.pdf").exists()
    assert page.toast.message.text() == "Saved Finance_Report_2026-03.pdf"
    assert page.exports.history.cell(0, "Result") == "Saved"


def test_a_failed_report_says_why(
    window: MainWindow, system: SystemServices, tmp_path: Path
) -> None:
    (tmp_path / "file").write_text("in the way")
    system.settings.update(export_folder=str(tmp_path / "file"))
    window.navigate_to(Section.REPORTS)
    page = window.reports_page
    page.exports.export()
    finish(page.exports.job)
    assert "Could not save" in page.toast.message.text()
    page.exports.history.selectRow(0)
    assert "Could not save" in page.exports.reason.text()
    assert not page.exports.open_button.isEnabled()


def test_importing_a_table(
    window: MainWindow, ledger: Ledger, system: SystemServices, tmp_path: Path
) -> None:
    path = csv_file(
        tmp_path / "list.csv",
        "When,Description,Amount",
        "2026-03-05,Tea,10",
        "2026-03-06,Bun,abc",
    )
    window.navigate_to(Section.REPORTS)
    page = window.reports_page
    page.show_view(IMPORT)
    view = page.imports
    view.open_file(path)
    finish(view.job)
    assert view.kind.value() is ImportKind.FINANCE_TABLE
    assert view.columns["amount"].value() == 2
    assert view.columns["date"].value() is None  # “When” is not a heading it knows.

    view.check()
    finish(view.job)
    assert "date" in page.toast.message.text()
    assert view.preview_card.isHidden()

    view.columns["date"].set_value(0)
    view.place.set_place(ledger.cash)
    view.check()
    finish(view.job)
    assert view.summary.text() == "1 new, 0 already saved, 1 problem, 0 left out"
    assert view.state.value() is RowState.ERROR
    assert view.rows.cell(0, "Description") == "Bun"
    assert count(ledger) == 0

    view.import_rows()
    finish(view.job)
    assert count(ledger) == 1
    assert page.toast.message.text() == "Imported 1 row. 1 problem row not imported"
    assert [b.kind for b in system.backups.backups()] == [BackupKind.BEFORE_IMPORT]


def test_changing_a_choice_discards_the_preview(
    window: MainWindow, ledger: Ledger, tmp_path: Path
) -> None:
    window.navigate_to(Section.REPORTS)
    window.reports_page.show_view(IMPORT)
    view = window.reports_page.imports
    view.open_file(finance_workbook(tmp_path / "m.xlsx"))
    finish(view.job)
    assert view.kind.value() is ImportKind.FINANCE_DATASHEET
    assert view.table_card.isHidden()
    view.check()
    finish(view.job)
    assert view.preview_card.isVisible()
    assert view.checks.records
    view.opening.toggle()
    assert view.preview_card.isHidden()
    view.import_rows()
    assert not view.job.is_busy
    assert count(ledger) == 0


def test_other_heading_row(window: MainWindow, tmp_path: Path) -> None:
    window.navigate_to(Section.REPORTS)
    window.reports_page.show_view(IMPORT)
    view = window.reports_page.imports
    view.open_file(csv_file(tmp_path / "a.csv", "Date,Amount", "Day,Cost", "2026-03-05,10"))
    finish(view.job)
    assert view.header_row.value() == 1
    view.header_row.set_value(2)
    finish(view.job)
    assert view.columns["date"].itemText(1) == "Day"


# --- Settings -------------------------------------------------------------------------


def test_theme_is_remembered(window: MainWindow, system: SystemServices) -> None:
    window.sidebar.theme_button.click()
    assert system.settings.preferences().theme == "light"
    general = window.settings_page.general
    assert general.theme.value() is Theme.LIGHT
    general.theme.set_value(Theme.DARK)
    assert system.settings.preferences().theme == "dark"


def test_restoring_asks_then_wants_a_new_window(
    window: MainWindow, ledger: Ledger, monkeypatch: pytest.MonkeyPatch
) -> None:
    window.navigate_to(Section.SETTINGS)
    page = window.settings_page
    page.show_view(BACKUP)
    view, asked, restarts = page.backups, [], []
    window.restart_requested.connect(restarts.append)
    view.back_up()
    finish(view.job)
    assert view.table.cell(0, "Kind") == "Made by you"
    ledger.spend(1_000)
    view.table.selectRow(0)
    answers = iter([False, True])
    monkeypatch.setattr(
        backup_view, "confirm", lambda _p, question, _a: asked.append(question) or next(answers)
    )
    view.restore_button.click()
    assert not view.job.is_busy
    view.restore_button.click()
    finish(view.job)
    assert len(asked) == 2
    assert restarts == [False]
    assert count(ledger) == 0


def test_retention_is_saved(window: MainWindow, system: SystemServices) -> None:
    window.navigate_to(Section.SETTINGS)
    window.settings_page.show_view(BACKUP)
    window.settings_page.backups.keep["keep_weekly"].setValue(9)
    window.settings_page.backups.daily.click()
    assert system.settings.preferences().keep_weekly == 9
    assert not system.settings.preferences().backup_daily


def test_change_history(window: MainWindow, ledger: Ledger) -> None:
    ledger.spend(1_000, title="Lamp")
    window.navigate_to(Section.SETTINGS)
    window.settings_page.show_view(HISTORY)
    view = window.settings_page.audit
    assert view.table.cell(0, "Record") == "Lamp"
    view.table.selectRow(0)
    fields = {change.field for change in view.changes.records}
    assert "amount_minor" in fields
    view.kind.set_value("finance_transactions")
    assert len(view.table.records) == 1


# --- PIN ------------------------------------------------------------------------------


def test_setting_a_pin_and_locking(window: MainWindow, system: SystemServices) -> None:
    window.navigate_to(Section.SETTINGS)
    general = window.settings_page.general
    dialog = general.set_pin()
    dialog.new.setText("2468")
    dialog.again.setText("8642")
    dialog.save.click()
    assert "not the same" in dialog.error.text()
    dialog.again.setText("2468")
    dialog.save.click()
    assert system.settings.has_pin

    general.lock_button.click()
    assert window.is_locked
    assert not window.pages.isVisible()
    window.lock_page.pin.setText("1111")
    window.lock_page.unlock()
    assert window.is_locked
    assert window.lock_page.error.text() == "Wrong PIN"
    window.lock_page.pin.setText("2468")
    window.lock_page.unlock()
    assert not window.is_locked
    assert window.pages.isVisible()


def test_a_new_window_starts_locked(
    qt_app: QApplication, finance: FinanceServices, health: HealthServices, system: SystemServices
) -> None:
    system.settings.set_pin("2468")
    window = MainWindow(ThemeManager(qt_app), finance, health, system)
    window.show()
    assert window.is_locked
    destroy(window)


# --- The whole app --------------------------------------------------------------------


def _windows(qt_app: QApplication) -> list[MainWindow]:
    return [w for w in qt_app.topLevelWidgets() if isinstance(w, MainWindow) and w.isVisible()]


def test_switching_to_demo_mode_and_back(
    qt_app: QApplication, config: AppConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[tuple[str, int]] = []

    def step() -> None:
        found = _windows(qt_app)
        if not found:
            QTimer.singleShot(50, step)
            return
        (window,) = found
        rows = window.finance_page._services.transactions.search(TransactionFilter(), limit=1)
        seen.append((window.windowTitle(), rows.total_count > 0))
        if len(seen) == 3:
            qt_app.quit()
            return
        QTimer.singleShot(200, step)
        window.settings_page.general.demo_button.click()

    QTimer.singleShot(200, step)
    assert main([]) == 0
    assert seen == [
        ("PersonalPulse", False),
        ("PersonalPulse (Demo)", True),
        ("PersonalPulse", False),
    ]


def test_reset_pin_from_the_command_line(qt_app: QApplication, system: SystemServices) -> None:
    system.settings.set_pin("2468")
    locked: list[bool] = []

    def look() -> None:
        locked.extend(window.is_locked for window in _windows(qt_app))
        qt_app.quit()

    QTimer.singleShot(300, look)
    assert main(["--reset-pin"]) == 0
    assert locked == [False]
    assert not system.settings.has_pin
