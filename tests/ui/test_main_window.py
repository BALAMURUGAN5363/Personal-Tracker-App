from __future__ import annotations

from collections.abc import Iterator

import pytest
from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel

from app.config import AppConfig
from app.main import main
from app.services.finance import FinanceServices
from app.services.health import HealthServices
from app.services.system import SystemServices
from app.ui.main_window import MainWindow
from app.ui.navigation import NAVIGATION_ITEMS, Section
from app.ui.theme_manager import Theme, ThemeManager
from tests.ui.windows import destroy


@pytest.fixture
def window(
    qt_app: QApplication, finance: FinanceServices, health: HealthServices, system: SystemServices
) -> Iterator[MainWindow]:
    window = MainWindow(ThemeManager(qt_app), finance, health, system)
    window.show()
    yield window
    destroy(window)


def test_sidebar_lists_the_five_sections() -> None:
    assert [item.title for item in NAVIGATION_ITEMS] == [
        "Overview",
        "Finance",
        "Health",
        "Reports",
        "Settings",
    ]


def test_clicking_the_sidebar_changes_the_page(window: MainWindow) -> None:
    assert window.current_section is Section.OVERVIEW
    for item in reversed(NAVIGATION_ITEMS):
        button = window.sidebar.button(item.section)
        QTest.mouseClick(button, Qt.MouseButton.LeftButton)
        assert window.current_section is item.section
        assert button.isChecked()
        title = window.pages.currentWidget().findChild(QLabel, "pageTitle")
        assert title.text() == item.title


def test_ctrl_number_shortcuts_change_the_page(window: MainWindow) -> None:
    window.activateWindow()
    assert QTest.qWaitForWindowActive(window)
    keys = [Qt.Key.Key_1, Qt.Key.Key_2, Qt.Key.Key_3, Qt.Key.Key_4, Qt.Key.Key_5]
    for key, item in reversed(list(zip(keys, NAVIGATION_ITEMS, strict=True))):
        QTest.keyClick(window, key, Qt.KeyboardModifier.ControlModifier)
        # Qt animates a shortcut's button press before it counts as a click.
        QTest.qWait(250)
        assert window.current_section is item.section


def test_theme_button_switches_both_ways(qt_app: QApplication, window: MainWindow) -> None:
    dark = qt_app.styleSheet()
    button = window.sidebar.theme_button
    assert button.text() == "Switch to light theme"
    QTest.mouseClick(button, Qt.MouseButton.LeftButton)
    assert qt_app.styleSheet() != dark
    assert button.text() == "Switch to dark theme"
    QTest.mouseClick(button, Qt.MouseButton.LeftButton)
    assert qt_app.styleSheet() == dark


def test_each_theme_has_a_style_sheet(qt_app: QApplication) -> None:
    for theme in Theme:
        ThemeManager(qt_app, theme)
        assert qt_app.styleSheet()


def test_app_starts_and_exits_cleanly(qt_app: QApplication, config: AppConfig) -> None:
    seen: list[str] = []

    def inspect_and_quit() -> None:
        seen.extend(
            widget.windowTitle()
            for widget in qt_app.topLevelWidgets()
            if isinstance(widget, MainWindow) and widget.isVisible()
        )
        qt_app.quit()

    QTimer.singleShot(200, inspect_and_quit)
    assert main(["--demo"]) == 0
    assert seen == ["PersonalPulse (Demo)"]
    assert (config.data_dir / "demo" / "personal_tracker.db").exists()
    assert not config.database_path.exists()
