"""The Health section: its header, period picker and four views."""

from __future__ import annotations

from PySide6.QtGui import QShowEvent
from PySide6.QtWidgets import (
    QButtonGroup,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from app.services.health import HealthServices
from app.ui.components.date_filter import DateFilter
from app.ui.components.toast import Toast
from app.ui.dialogs.add_health_entry import AddHealthEntryDialog
from app.ui.pages.habits_goals_page import HabitsGoalsPage
from app.ui.pages.health_analytics_page import HealthAnalyticsPage
from app.ui.pages.health_dashboard import HealthDashboard
from app.ui.pages.health_entry_page import HealthEntryPage
from app.ui.theme_manager import ThemeManager


class HealthPage(QWidget):
    def __init__(self, title: str, services: HealthServices, theme_manager: ThemeManager) -> None:
        super().__init__()
        tokens = theme_manager.theme.tokens
        self.date_filter = DateFilter()
        self.dashboard = HealthDashboard(services, tokens)
        self.entries = HealthEntryPage(services, tokens)
        self.analytics = HealthAnalyticsPage(services, tokens)
        self.habits_goals = HabitsGoalsPage(services, tokens)
        self._pages = (self.dashboard, self.entries, self.analytics, self.habits_goals)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(32, 28, 24, 16)
        layout.setSpacing(12)
        header = QHBoxLayout()
        heading = QLabel(title)
        heading.setObjectName("pageTitle")
        self.add_button = QPushButton("Log health")
        self.add_button.setObjectName("primary")
        self.add_button.setToolTip("Log health (Ctrl+H)")
        self.add_button.clicked.connect(lambda: self.add_entry())
        header.addWidget(heading)
        header.addStretch(1)
        header.addWidget(self.add_button)
        layout.addLayout(header)

        self.views = QStackedWidget()
        self._tabs = QButtonGroup(self)
        bar = QHBoxLayout()
        bar.setSpacing(0)
        names = ("Dashboard", "Daily log", "Analytics", "Habits and goals")
        for index, (text, page) in enumerate(zip(names, self._pages, strict=True)):
            tab = QPushButton(text)
            tab.setObjectName("tab")
            tab.setCheckable(True)
            self._tabs.addButton(tab, index)
            self.views.addWidget(page)
            bar.addWidget(tab)
        bar.addStretch(1)
        layout.addLayout(bar)
        picker = QHBoxLayout()
        picker.addStretch(1)
        picker.addWidget(self.date_filter)
        layout.addLayout(picker)
        layout.addWidget(self.views, stretch=1)
        self.toast = Toast(self)

        self._tabs.button(0).setChecked(True)
        self._tabs.idClicked.connect(self.show_view)
        self.date_filter.period_changed.connect(self.refresh)
        for page in self._pages:
            page.changed.connect(self._on_changed)
            page.failed.connect(self._on_failed)
        theme_manager.theme_changed.connect(lambda _name: self._set_theme(theme_manager))

    def _set_theme(self, theme_manager: ThemeManager) -> None:
        for page in self._pages:
            page.set_theme(theme_manager.theme.tokens)

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self.refresh()

    def show_view(self, index: int) -> None:
        self._tabs.button(index).setChecked(True)
        self.views.setCurrentIndex(index)
        self.date_filter.setVisible(self.views.currentWidget() is not self.habits_goals)
        self.refresh()

    def refresh(self) -> None:
        """Reload the view on screen. The others reload when they are opened."""
        view = self.views.currentWidget()
        if view is self.habits_goals:
            self.habits_goals.refresh()
        else:
            view.refresh(self.date_filter.period())

    def add_entry(self) -> AddHealthEntryDialog:
        """Log today, or carry on with what is already logged for it."""
        return self.entries.add_entry()

    def explain_undo(self) -> None:
        self.toast.show_message("Undo works for finance entries only")

    def _on_changed(self, message: str, _can_undo: bool) -> None:
        self.refresh()
        self.toast.show_message(message)

    def _on_failed(self, message: str) -> None:
        self.refresh()
        self.toast.show_message(message)
