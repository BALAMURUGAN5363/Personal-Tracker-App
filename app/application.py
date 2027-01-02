"""Application startup."""

from __future__ import annotations

import logging
import sys
from types import TracebackType

from PySide6.QtWidgets import QApplication, QMessageBox

from app.config import AppConfig
from app.core.constants import APP_NAME
from app.core.exceptions import PersonalPulseError
from app.core.logging_config import configure_logging
from app.database.engine import initialize_database
from app.database.session import create_session_factory
from app.services.finance import create_finance_services
from app.services.health import create_health_services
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

    previous_hook = sys.excepthook
    sys.excepthook = _report_unexpected_error
    try:
        factory = create_session_factory(engine)
        window = MainWindow(
            ThemeManager(qt_app),
            create_finance_services(factory),
            create_health_services(factory),
            demo_mode=config.demo_mode,
        )
        window.show()
        return qt_app.exec()
    finally:
        sys.excepthook = previous_hook
        engine.dispose()


def _report_unexpected_error(
    kind: type[BaseException], error: BaseException, traceback: TracebackType | None
) -> None:
    """Log an error raised while handling a click or key, and say that something failed."""
    logger.error("Unexpected error", exc_info=(kind, error, traceback))
    if not issubclass(kind, KeyboardInterrupt):
        QMessageBox.warning(
            None,
            APP_NAME,
            f"Something went wrong, and your last action may not have been saved.\n\n{error}",
        )
