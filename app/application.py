"""Application startup."""

from __future__ import annotations

import logging
import sys

from PySide6.QtWidgets import QApplication, QMessageBox

from app.config import AppConfig
from app.core.constants import APP_NAME
from app.core.exceptions import PersonalPulseError
from app.core.logging_config import configure_logging
from app.database.engine import initialize_database
from app.ui.main_window import MainWindow
from app.ui.theme_manager import ThemeManager

logger = logging.getLogger(__name__)


def run(config: AppConfig) -> int:
    """Prepare storage, show the window and return the process exit code."""
    qt_app = QApplication.instance() or QApplication(sys.argv[:1])
    assert isinstance(qt_app, QApplication)
    qt_app.setApplicationName(APP_NAME)
    qt_app.setStyle("Fusion")

    try:
        config.ensure_directories()
        configure_logging(config.logs_dir)
        engine = initialize_database(config)
    except (PersonalPulseError, OSError) as exc:
        logger.exception("Startup failed")
        QMessageBox.critical(None, APP_NAME, f"{APP_NAME} could not start.\n\n{exc}")
        return 1

    try:
        window = MainWindow(ThemeManager(qt_app), demo_mode=config.demo_mode)
        window.show()
        return qt_app.exec()
    finally:
        engine.dispose()
