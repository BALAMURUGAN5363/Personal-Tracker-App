"""Application startup."""

from __future__ import annotations

import logging
import sys
from types import TracebackType

from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication, QMessageBox

from app.config import AppConfig
from app.core.constants import APP_NAME
from app.core.exceptions import PersonalPulseError
from app.core.logging_config import configure_logging
from app.database.engine import initialize_database
from app.database.session import create_session_factory
from app.services.finance import create_finance_services
from app.services.health import create_health_services
from app.services.system import create_system_services
from app.services.system.demo_data import add_demo_data
from app.ui.main_window import MainWindow
from app.ui.theme_manager import Theme, ThemeManager

logger = logging.getLogger(__name__)


def run(config: AppConfig, *, reset_pin: bool = False) -> int:
    """Show the window until the user closes it, and return the process exit code."""
    qt_app = QApplication.instance() or QApplication(sys.argv[:1])
    assert isinstance(qt_app, QApplication)
    qt_app.setApplicationName(APP_NAME)
    qt_app.setStyle("Fusion")

    previous_hook = sys.excepthook
    sys.excepthook = _report_unexpected_error
    try:
        message = ""
        while True:
            code, switch_demo = _run_window(qt_app, config, message, reset_pin=reset_pin)
            if switch_demo is None:
                return code
            reset_pin = False
            message = "" if switch_demo else "Backup restored"
            if switch_demo:
                config = config.with_demo(not config.demo_mode)
    finally:
        sys.excepthook = previous_hook


def _run_window(
    qt_app: QApplication, config: AppConfig, message: str, *, reset_pin: bool
) -> tuple[int, bool | None]:
    """One window over one database.

    Returns the exit code, and what the window asked for: ``None`` to end the app, or
    whether to switch demo mode before opening a new window.
    """
    try:
        config.ensure_directories()
        configure_logging(config.logs_dir)
        engine = initialize_database(config)
    except (PersonalPulseError, OSError) as exc:
        logger.exception("Startup failed")
        QMessageBox.critical(None, APP_NAME, f"{APP_NAME} could not start.\n\n{exc}")
        return 1, None

    try:
        factory = create_session_factory(engine)
        if config.demo_mode:
            add_demo_data(factory)
        finance, health = create_finance_services(factory), create_health_services(factory)
        system = create_system_services(config, engine, finance, health)
        if reset_pin:
            system.settings.reset_pin()
        themes = ThemeManager(qt_app, Theme(system.settings.preferences().theme))
        window = MainWindow(themes, finance, health, system)
        restart: list[bool] = []

        def leave(switch_demo: bool) -> None:
            restart.append(switch_demo)
            window.close()

        window.restart_requested.connect(leave)
        window.show()
        window.start_automatic_backups()
        if message:
            window.toast.show_message(message)
        code = qt_app.exec()
        window.close()
        window.deleteLater()
        themes.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
        return code, restart[0] if restart else None
    finally:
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
