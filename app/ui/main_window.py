"""The application window: sidebar on the left, one page per section on the right."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QTimer, Signal
from PySide6.QtGui import QCloseEvent, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QHBoxLayout,
    QMainWindow,
    QStackedWidget,
    QWidget,
)

from app.core.constants import APP_NAME
from app.services.finance import FinanceServices
from app.services.health import HealthServices
from app.services.overview_service import OverviewService
from app.services.system import SystemServices
from app.ui.components.toast import Toast
from app.ui.navigation import NAVIGATION_ITEMS, NavigationSidebar, Section
from app.ui.pages.finance_page import FinancePage
from app.ui.pages.health_page import HealthPage
from app.ui.pages.lock_page import LockPage
from app.ui.pages.overview_page import OverviewPage
from app.ui.pages.reports_page import ReportsPage
from app.ui.pages.settings_page import SettingsPage
from app.ui.theme_manager import ThemeManager
from app.workers.backup_worker import AutomaticBackupWorker
from app.workers.base import finish_running

AUTOMATIC_BACKUP_CHECK_MS = 60 * 60 * 1000


class MainWindow(QMainWindow):
    # The whole window has to be made again: after a restore (False) or to switch demo mode.
    restart_requested = Signal(bool)

    def __init__(
        self,
        theme_manager: ThemeManager,
        finance: FinanceServices,
        health: HealthServices,
        system: SystemServices,
    ) -> None:
        super().__init__()
        self._theme_manager = theme_manager
        self._system = system
        self.setWindowTitle(f"{APP_NAME} (Demo)" if system.config.demo_mode else APP_NAME)
        self.resize(1200, 760)
        self.setMinimumSize(920, 560)

        self.sidebar = NavigationSidebar()
        self.pages = QStackedWidget()
        self.pages.setObjectName("pages")
        self._page_indexes: dict[Section, int] = {}
        for item in NAVIGATION_ITEMS:
            page: QWidget
            if item.section is Section.OVERVIEW:
                page = self.overview_page = OverviewPage(
                    item.title, OverviewService(finance, health), theme_manager.theme.tokens
                )
            elif item.section is Section.FINANCE:
                page = self.finance_page = FinancePage(item.title, finance, theme_manager)
            elif item.section is Section.HEALTH:
                page = self.health_page = HealthPage(item.title, health, theme_manager)
            elif item.section is Section.REPORTS:
                page = self.reports_page = ReportsPage(item.title, system, theme_manager)
            else:
                page = self.settings_page = SettingsPage(item.title, system, theme_manager)
            self._page_indexes[item.section] = self.pages.addWidget(page)

        central = QWidget()
        layout = QHBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.sidebar)
        layout.addWidget(self.pages, stretch=1)
        self.lock_page = LockPage(system.settings)
        self._content = central
        self._screens = QStackedWidget()
        self._screens.addWidget(central)
        self._screens.addWidget(self.lock_page)
        self.setCentralWidget(self._screens)
        self.toast = Toast(central)

        self.sidebar.section_selected.connect(self.navigate_to)
        self.sidebar.theme_toggle_requested.connect(theme_manager.toggle)
        theme_manager.theme_changed.connect(self._on_theme)
        self.overview_page.log_requested.connect(
            lambda: self._run(Section.HEALTH, self.health_page.add_entry)
        )
        self.overview_page.expense_requested.connect(
            lambda: self._run(Section.FINANCE, self.finance_page.add_expense)
        )
        self.overview_page.payments_requested.connect(
            lambda day: self._run(Section.FINANCE, lambda: self.finance_page.show_payments(day))
        )
        self._update_theme_button()
        self.navigate_to(Section.OVERVIEW)
        self.lock_page.unlocked.connect(self._on_unlocked)
        self.settings_page.general.lock_requested.connect(self.lock)
        self.settings_page.general.demo_requested.connect(self._switch_demo)
        self.settings_page.backups.restored.connect(lambda: self.restart_requested.emit(False))
        self._backup_timer = QTimer(self)
        self._backup_timer.setInterval(AUTOMATIC_BACKUP_CHECK_MS)
        self._backup_timer.timeout.connect(self.back_up_if_due)
        # On the content, so they work from every section but not while the app is locked.
        for keys, action in (
            ("Ctrl+E", self.finance_page.add_expense),
            ("Ctrl+I", self.finance_page.add_income),
            ("Ctrl+T", self.finance_page.add_transfer),
            ("Ctrl+F", self.finance_page.show_search),
        ):
            QShortcut(
                QKeySequence(keys), central, lambda run=action: self._run(Section.FINANCE, run)
            )
        QShortcut(
            QKeySequence("Ctrl+H"),
            central,
            lambda: self._run(Section.HEALTH, self.health_page.add_entry),
        )
        QShortcut(QKeySequence("Ctrl+Z"), central, self._undo)
        QShortcut(QKeySequence("Ctrl+L"), central, self.lock)
        if system.settings.has_pin:
            self.lock()

    # --- Lock, backup and closing -------------------------------------------------------

    @property
    def is_locked(self) -> bool:
        return self._screens.currentWidget() is self.lock_page

    def lock(self) -> None:
        if not self._system.settings.has_pin:
            self.toast.show_message("Set a PIN under Settings first")
            return
        self._screens.setCurrentWidget(self.lock_page)
        self.lock_page.prepare()

    def _on_unlocked(self) -> None:
        self._screens.setCurrentWidget(self._content)
        self._content.setFocus()

    def start_automatic_backups(self) -> None:
        """Make today's backup if it is missing, and look again every hour."""
        if not self._system.config.demo_mode:
            self._backup_timer.start()
            self.back_up_if_due()

    def back_up_if_due(self) -> None:
        worker = AutomaticBackupWorker(self._system.backups, self._system.settings.preferences())
        worker.failed.connect(self._on_backup_failed)
        worker.begin()

    def _on_backup_failed(self, message: str) -> None:
        self.toast.show_message(f"No automatic backup today. {message}")

    def _switch_demo(self, _demo_mode: bool) -> None:
        self.restart_requested.emit(True)

    def closeEvent(self, event: QCloseEvent) -> None:
        finish_running()
        super().closeEvent(event)

    @property
    def current_section(self) -> Section:
        index = self.pages.currentIndex()
        return next(section for section, page in self._page_indexes.items() if page == index)

    def navigate_to(self, section: Section | str) -> None:
        section = Section(section)
        self.pages.setCurrentIndex(self._page_indexes[section])
        self.sidebar.set_current(section)

    def _run(self, section: Section, action: Callable[[], object]) -> None:
        self.navigate_to(section)
        action()

    def _undo(self) -> None:
        # Undoing a transaction while looking at something else would be a surprise.
        if self.current_section is Section.HEALTH:
            self.health_page.explain_undo()
        elif self.current_section in (Section.REPORTS, Section.SETTINGS):
            self.toast.show_message("Undo works for finance entries only")
        else:
            self._run(Section.FINANCE, self.finance_page.undo)

    def _on_theme(self, theme: str) -> None:
        self._update_theme_button()
        self._system.settings.update(theme=theme)

    def _update_theme_button(self) -> None:
        self.sidebar.theme_button.setText(
            f"Switch to {self._theme_manager.theme.opposite.value} theme"
        )
