"""Checks that a packaged build is complete, for ``scripts/build_windows.py``.

A frozen program can start and still lack a file it reads later, such as a migration, a style
sheet or a font. This goes through each of those once, in a new folder with made-up data. The
program has no console, so the result is written to ``self_test.json`` in that folder.
"""

from __future__ import annotations

import json
import sys
import traceback
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path

from alembic.migration import MigrationContext
from PySide6.QtGui import QIcon, QImageReader
from PySide6.QtWidgets import QApplication
from sqlalchemy import Engine

from app import __version__
from app.config import AppConfig
from app.core.constants import ReportKind
from app.core.date_utils import DatePreset, resolve_preset
from app.core.logging_config import configure_logging
from app.database.engine import initialize_database, known_revisions
from app.database.session import create_session_factory
from app.schemas.reports import ReportOptions
from app.services.finance import create_finance_services
from app.services.health import create_health_services
from app.services.reports.report_service import EXPORT_FORMATS
from app.services.system import SystemServices, create_system_services
from app.services.system.backup_service import check_backup
from app.services.system.demo_data import add_demo_data
from app.ui.main_window import MainWindow
from app.ui.navigation import Section
from app.ui.theme_manager import ICON_PATH, STYLES_DIR, Theme, ThemeManager

RESULT_FILENAME = "self_test.json"


class SelfTestError(Exception):
    """Something the program needs is missing or does not work."""


def run_self_test(folder: Path) -> int:
    """Return 0 if everything works. ``folder`` must be empty or not exist yet."""
    if folder.exists() and any(folder.iterdir()):
        return 2  # Never near anyone's data, and nothing is written there.
    folder.mkdir(parents=True, exist_ok=True)
    passed: list[str] = []
    error = None
    try:
        for name in _checks(AppConfig(folder.resolve() / "demo", demo_mode=True)):
            passed.append(name)
    except Exception:
        error = traceback.format_exc()
    result = {
        "ok": error is None,
        "version": __version__,
        "frozen": bool(getattr(sys, "frozen", False)),
        "passed": passed,
        "error": error,
    }
    (folder / RESULT_FILENAME).write_text(json.dumps(result, indent=2), encoding="utf-8")
    return 0 if error is None else 1


def _checks(config: AppConfig) -> Iterator[str]:
    """Yield the name of each check once it has passed."""
    config.ensure_directories()
    configure_logging(config.logs_dir)
    engine = initialize_database(config)
    try:
        _require_newest_schema(engine)
        yield "migrations"
        factory = create_session_factory(engine)
        add_demo_data(factory)
        finance, health = create_finance_services(factory), create_health_services(factory)
        system = create_system_services(config, engine, finance, health)
        yield "demo data"

        qt_app = QApplication.instance() or QApplication(sys.argv[:1])
        assert isinstance(qt_app, QApplication)
        _require_pictures()
        yield "icons"
        themes = ThemeManager(qt_app)
        with closing(MainWindow(themes, finance, health, system)) as window:
            window.show()
            for theme in Theme:
                themes.apply(theme)
                for section in Section:
                    window.navigate_to(section)
                    qt_app.processEvents()
                    _require(not window.grab().isNull(), f"{section} could not be drawn")
        yield "every section in both themes"

        yield from _reports(config, system)
        check_backup(system.backups.create().path)
        yield "backup"
    finally:
        engine.dispose()


def _reports(config: AppConfig, system: SystemServices) -> Iterator[str]:
    for kind in ReportKind:
        options = ReportOptions(kind=kind, period=resolve_preset(DatePreset.LAST_3_MONTHS))
        for export_format in EXPORT_FORMATS:
            saved = system.reports.export(options, export_format, config.exports_dir)
            _require(saved.size_bytes > 0, f"{saved.path.name} is empty")
            yield f"{kind} report as {export_format}"


def _require_newest_schema(engine: Engine) -> None:
    with engine.connect() as connection:
        heads = MigrationContext.configure(connection).get_current_heads()
    _require(len(heads) == 1 and heads[0] in known_revisions(), f"Unexpected schema {heads}")


def _require_pictures() -> None:
    _require(not QIcon(str(ICON_PATH)).pixmap(32, 32).isNull(), f"No icon at {ICON_PATH}")
    pictures = sorted(STYLES_DIR.glob("*.svg"))
    _require(bool(pictures), f"No pictures in {STYLES_DIR}")
    for picture in pictures:
        # The style sheets draw these with Qt's SVG plug-in, which is a file of its own.
        _require(not QImageReader(str(picture)).read().isNull(), f"Cannot draw {picture.name}")


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise SelfTestError(message)
