"""The sidebar and the list of top-level sections."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QButtonGroup, QFrame, QLabel, QPushButton, QVBoxLayout, QWidget

from app.core.constants import APP_NAME


class Section(StrEnum):
    OVERVIEW = "overview"
    FINANCE = "finance"
    HEALTH = "health"
    REPORTS = "reports"
    SETTINGS = "settings"


@dataclass(frozen=True, slots=True)
class NavigationItem:
    section: Section
    title: str
    description: str


NAVIGATION_ITEMS = (
    NavigationItem(
        Section.OVERVIEW, "Overview", "Your month and your day at a glance will appear here."
    ),
    NavigationItem(
        Section.FINANCE, "Finance", "Accounts, income, spending and budgets will appear here."
    ),
    NavigationItem(
        Section.HEALTH, "Health", "Daily entries, habits and health trends will appear here."
    ),
    NavigationItem(Section.REPORTS, "Reports", "PDF, Excel and CSV exports will appear here."),
    NavigationItem(
        Section.SETTINGS, "Settings", "Preferences, backups and security will appear here."
    ),
)


class NavigationSidebar(QFrame):
    """One button per section. Emits ``section_selected`` when the user picks one."""

    section_selected = Signal(str)
    theme_toggle_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("sidebar")
        self.setFixedWidth(216)
        self._buttons: dict[Section, QPushButton] = {}
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 20, 12, 16)
        layout.setSpacing(4)
        brand = QLabel(APP_NAME)
        brand.setObjectName("brand")
        layout.addWidget(brand)
        layout.addSpacing(16)

        for number, item in enumerate(NAVIGATION_ITEMS, start=1):
            button = QPushButton(item.title)
            button.setObjectName("navButton")
            button.setCheckable(True)
            button.setShortcut(f"Ctrl+{number}")
            button.setToolTip(f"{item.title} (Ctrl+{number})")
            button.clicked.connect(
                lambda _checked=False, section=item.section: self.section_selected.emit(section)
            )
            self._group.addButton(button)
            self._buttons[item.section] = button
            layout.addWidget(button)

        layout.addStretch(1)
        self.theme_button = QPushButton()
        self.theme_button.setObjectName("themeButton")
        self.theme_button.clicked.connect(self.theme_toggle_requested)
        layout.addWidget(self.theme_button)

    def button(self, section: Section) -> QPushButton:
        return self._buttons[section]

    def set_current(self, section: Section) -> None:
        self._buttons[section].setChecked(True)
