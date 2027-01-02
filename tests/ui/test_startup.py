"""Starting, failing to start, and errors that nobody expected."""

from __future__ import annotations

import json
import logging
import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QMessageBox

from app import application, self_test
from app.config import AppConfig
from app.main import main


@pytest.fixture(autouse=True)
def close_log_files() -> Iterator[None]:
    root = logging.getLogger()
    before, level = list(root.handlers), root.level
    yield
    for handler in set(root.handlers) - set(before):
        root.removeHandler(handler)
        handler.close()
    root.setLevel(level)


@pytest.fixture
def messages(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    shown: list[str] = []
    for kind in ("critical", "warning"):
        monkeypatch.setattr(QMessageBox, kind, lambda _parent, _title, text: shown.append(text))
    return shown


def _log(config: AppConfig) -> str:
    return (config.logs_dir / "personal_pulse.log").read_text(encoding="utf-8")


def test_a_damaged_database_is_explained(
    qt_app: QApplication, config: AppConfig, messages: list[str]
) -> None:
    config.ensure_directories()
    config.database_path.write_bytes(b"not a database" * 200)
    assert main([]) == 1
    (text,) = messages
    assert "could not start" in text and str(config.database_path) in text
    assert "Startup failed" in _log(config)


def test_a_newer_database_is_explained(
    qt_app: QApplication, config: AppConfig, factory: object, messages: list[str]
) -> None:
    with sqlite3.connect(config.database_path) as database:
        database.execute("UPDATE alembic_version SET version_num = 'from_the_future'")
    database.close()
    assert main([]) == 1
    assert "newer version of the app" in messages[0]


def test_an_unexpected_failure_points_to_the_log(
    qt_app: QApplication,
    config: AppConfig,
    messages: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def broken(*_args: object) -> None:
        raise KeyError("internal detail")

    monkeypatch.setattr(application, "MainWindow", broken)
    assert main([]) == 1
    assert "log file" in messages[0] and str(config.logs_dir) in messages[0]
    assert "internal detail" not in messages[0]
    assert "internal detail" in _log(config)


def test_an_error_after_a_click_is_logged_and_reported_once(
    qt_app: QApplication,
    config: AppConfig,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    shown: list[str] = []

    def broken() -> None:
        raise RuntimeError("internal detail")

    def warn(_parent: object, _title: str, text: str) -> None:
        shown.append(text)
        if len(shown) < 5:  # As when the page behind the message is drawn again.
            application._report_unexpected_error(RuntimeError, RuntimeError("again"), None)

    monkeypatch.setattr(QMessageBox, "warning", warn)
    QTimer.singleShot(50, broken)
    QTimer.singleShot(200, qt_app.quit)
    assert main([]) == 0
    (text,) = shown
    assert "may not have been saved" in text and "internal detail" not in text
    assert "internal detail" in _log(config) and "again" in _log(config)


def test_self_test_passes_and_leaves_the_real_data_alone(
    qt_app: QApplication, config: AppConfig, tmp_path: Path
) -> None:
    folder = tmp_path / "check"
    assert main(["--self-test", str(folder)]) == 0
    result = json.loads((folder / self_test.RESULT_FILENAME).read_text(encoding="utf-8"))
    assert result["ok"] and not result["frozen"]
    assert len(result["passed"]) == 11
    assert not config.data_dir.exists()


def test_self_test_reports_what_is_missing(
    qt_app: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(self_test, "ICON_PATH", tmp_path / "gone.ico")
    folder = tmp_path / "check"
    assert self_test.run_self_test(folder) == 1
    result = json.loads((folder / self_test.RESULT_FILENAME).read_text(encoding="utf-8"))
    assert not result["ok"]
    assert "gone.ico" in result["error"]
    assert result["passed"] == ["migrations", "demo data"]


def test_self_test_refuses_a_folder_in_use(tmp_path: Path) -> None:
    (tmp_path / "personal_tracker.db").write_bytes(b"mine")
    assert self_test.run_self_test(tmp_path) == 2
    assert [path.name for path in tmp_path.iterdir()] == ["personal_tracker.db"]
