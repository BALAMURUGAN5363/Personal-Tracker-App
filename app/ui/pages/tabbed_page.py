"""A section made of a title, a row of tabs and messages at the bottom."""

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

from app.ui.components.toast import Toast
from app.ui.pages.planning_page import PlanningPage
from app.ui.theme_manager import ThemeManager


class SystemView[S](PlanningPage[S]):
    """A tab that can reload itself."""

    def refresh(self) -> None:
        raise NotImplementedError


class TabbedPage(QWidget):
    def __init__(
        self, title: str, tabs: dict[str, SystemView], theme_manager: ThemeManager
    ) -> None:
        super().__init__()
        self._theme_manager = theme_manager
        self._pages = tuple(tabs.values())
        layout = QVBoxLayout(self)
        layout.setContentsMargins(32, 28, 24, 16)
        layout.setSpacing(12)
        heading = QLabel(title)
        heading.setObjectName("pageTitle")
        layout.addWidget(heading)
        self.views = QStackedWidget()
        self._tabs = QButtonGroup(self)
        bar = QHBoxLayout()
        bar.setSpacing(0)
        for index, (text, page) in enumerate(tabs.items()):
            tab = QPushButton(text)
            tab.setObjectName("tab")
            tab.setCheckable(True)
            self._tabs.addButton(tab, index)
            self.views.addWidget(page)
            bar.addWidget(tab)
            page.changed.connect(self._on_changed)
            page.failed.connect(self._on_failed)
        bar.addStretch(1)
        layout.addLayout(bar)
        layout.addWidget(self.views, stretch=1)
        self.toast = Toast(self)
        self._tabs.button(0).setChecked(True)
        self._tabs.idClicked.connect(self.show_view)
        theme_manager.theme_changed.connect(self._set_theme)

    def _set_theme(self) -> None:
        for page in self._pages:
            page.set_theme(self._theme_manager.theme.tokens)

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self.refresh()

    def show_view(self, index: int) -> None:
        self._tabs.button(index).setChecked(True)
        self.views.setCurrentIndex(index)
        self.refresh()

    def refresh(self) -> None:
        """Reload the tab on screen. The others reload when they are opened."""
        self._pages[self.views.currentIndex()].refresh()

    def _on_changed(self, message: str, _can_undo: bool) -> None:
        self.refresh()
        self.toast.show_message(message)

    def _on_failed(self, message: str) -> None:
        self.refresh()
        self.toast.show_message(message)
