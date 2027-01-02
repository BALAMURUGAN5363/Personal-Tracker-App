"""The application window: sidebar on the left, one page per section on the right."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from app.core.constants import APP_NAME
from app.services.finance import FinanceServices
from app.services.health import HealthServices
from app.services.overview_service import OverviewService
from app.ui.navigation import NAVIGATION_ITEMS, NavigationItem, NavigationSidebar, Section
from app.ui.pages.finance_page import FinancePage
from app.ui.pages.health_page import HealthPage
from app.ui.pages.overview_page import OverviewPage
from app.ui.theme_manager import ThemeManager


class PlaceholderPage(QWidget):
    """Stands in for a section until its phase is built."""

    def __init__(self, item: NavigationItem, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(32, 28, 32, 32)
        layout.setSpacing(20)

        title = QLabel(item.title)
        title.setObjectName("pageTitle")
        layout.addWidget(title)

        card = QFrame()
        card.setObjectName("card")
        card_layout = QVBoxLayout(card)
        message = QLabel(item.description)
        message.setObjectName("placeholderText")
        message.setAlignment(Qt.AlignmentFlag.AlignCenter)
        message.setWordWrap(True)
        card_layout.addWidget(message)
        layout.addWidget(card, stretch=1)


class MainWindow(QMainWindow):
    def __init__(
        self,
        theme_manager: ThemeManager,
        finance: FinanceServices,
        health: HealthServices,
        *,
        demo_mode: bool = False,
    ) -> None:
        super().__init__()
        self._theme_manager = theme_manager
        self.setWindowTitle(f"{APP_NAME} (Demo)" if demo_mode else APP_NAME)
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
            else:
                page = PlaceholderPage(item)
            self._page_indexes[item.section] = self.pages.addWidget(page)

        central = QWidget()
        layout = QHBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.sidebar)
        layout.addWidget(self.pages, stretch=1)
        self.setCentralWidget(central)

        self.sidebar.section_selected.connect(self.navigate_to)
        self.sidebar.theme_toggle_requested.connect(theme_manager.toggle)
        theme_manager.theme_changed.connect(self._update_theme_button)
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
        # On the window, so they work from every section.
        for keys, action in (
            ("Ctrl+E", self.finance_page.add_expense),
            ("Ctrl+I", self.finance_page.add_income),
            ("Ctrl+T", self.finance_page.add_transfer),
            ("Ctrl+F", self.finance_page.show_search),
        ):
            QShortcut(QKeySequence(keys), self, lambda run=action: self._run(Section.FINANCE, run))
        QShortcut(
            QKeySequence("Ctrl+H"),
            self,
            lambda: self._run(Section.HEALTH, self.health_page.add_entry),
        )
        QShortcut(QKeySequence("Ctrl+Z"), self, self._undo)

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
        # Undoing a transaction while looking at health entries would be a surprise.
        if self.current_section is Section.HEALTH:
            self.health_page.explain_undo()
        else:
            self._run(Section.FINANCE, self.finance_page.undo)

    def _update_theme_button(self) -> None:
        self.sidebar.theme_button.setText(
            f"Switch to {self._theme_manager.theme.opposite.value} theme"
        )
