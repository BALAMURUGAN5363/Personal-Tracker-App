"""Opens every view and presses every button, with and without data."""

from __future__ import annotations

import re
from collections.abc import Iterator

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QDialog,
    QFileDialog,
    QLabel,
    QPushButton,
    QTableWidget,
    QWidget,
)
from sqlalchemy.orm import Session, sessionmaker

from app.services.finance import FinanceServices
from app.services.health import HealthServices
from app.services.system import SystemServices
from app.services.system.demo_data import add_demo_data
from app.ui.components import files
from app.ui.main_window import MainWindow
from app.ui.navigation import Section
from app.ui.theme_manager import ThemeManager
from app.workers.base import finish_running
from tests.ui.windows import destroy, wait_until

# What a missing value looks like when nobody turned it into N/A.
_RAW = re.compile(r"\b(None|nan|inf|NaN|Infinity)\b|#DIV/0!|Decimal\(")


@pytest.fixture(params=["empty", "with data"])
def window(
    request: pytest.FixtureRequest,
    qt_app: QApplication,
    factory: sessionmaker[Session],
    finance: FinanceServices,
    health: HealthServices,
    system: SystemServices,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[MainWindow]:
    if request.param == "with data":
        add_demo_data(factory)
    for chooser in ("getOpenFileName", "getSaveFileName"):
        monkeypatch.setattr(QFileDialog, chooser, lambda *_args, **_options: ("", ""))
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *_args, **_options: "")
    monkeypatch.setattr(files.QDesktopServices, "openUrl", lambda _url: True)
    window = MainWindow(ThemeManager(qt_app), finance, health, system)
    window.resize(1400, 900)
    window.show()
    yield window
    finish_running()
    destroy(window)


def _views(window: MainWindow) -> Iterator[tuple[str, QWidget]]:
    """Every section, and every tab in it, as it is shown."""
    for section in Section:
        window.navigate_to(section)
        page = window.pages.currentWidget()
        tabs = [b for b in page.findChildren(QPushButton, "tab") if b.isVisibleTo(page)]
        for tab in tabs or [None]:
            if tab is not None:
                tab.click()
            QApplication.processEvents()
            yield f"{section} {tab.text() if tab else ''}".strip(), page


def test_no_view_shows_a_raw_missing_value(window: MainWindow) -> None:
    seen = []
    for name, page in _views(window):
        texts = [label.text() for label in page.findChildren(QLabel) if label.isVisible()]
        for table in page.findChildren(QTableWidget):
            if table.isVisible():
                texts += [
                    item.text()
                    for row in range(table.rowCount())
                    for column in range(table.columnCount())
                    if (item := table.item(row, column)) is not None
                ]
        assert texts, name
        if (
            name == Section.OVERVIEW
            and window.overview_page.cards["missing"].value.text() == "None"
        ):
            texts.remove("None")  # No missing days, in words.
        assert [text for text in texts if _RAW.search(text)] == [], name
        seen.append(name)
    assert len(seen) == 17


def test_every_button_can_be_pressed(window: MainWindow) -> None:
    """Every dialog is cancelled, so nothing is saved apart from a backup and a report."""
    dialogs: set[str] = set()

    def cancel_dialogs() -> None:
        dialog = QApplication.activeModalWidget()
        if isinstance(dialog, QDialog) and dialog.isVisible():
            dialogs.add(dialog.windowTitle())
            dialog.reject()

    closer = QTimer(window)
    closer.timeout.connect(cancel_dialogs)
    closer.start(5)
    pressed = 0
    for _name, page in _views(window):
        for table in page.findChildren(QTableWidget):
            if table.isVisible() and table.rowCount():
                table.selectRow(0)
        texts = [
            (button.text(), index)
            for index, button in enumerate(page.findChildren(QPushButton))
            if button.isVisible() and button.isEnabled() and button.objectName() != "tab"
        ]
        for text, index in texts:
            # A button can go, or be replaced, because of the one before it.
            buttons: list[QAbstractButton] = page.findChildren(QPushButton)
            if index >= len(buttons) or not buttons[index].isVisible():
                continue
            if buttons[index].text() == text and buttons[index].isEnabled():
                buttons[index].click()
                pressed += 1
                wait_until(lambda: QApplication.activeModalWidget() is None)
    closer.stop()
    assert pressed > 40
    assert len(dialogs) >= 10
