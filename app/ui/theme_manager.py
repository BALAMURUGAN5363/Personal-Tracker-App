"""Loads and applies the dark and light Qt style sheets."""

from __future__ import annotations

from enum import StrEnum
from pathlib import Path

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication

STYLES_DIR = Path(__file__).resolve().parent / "styles"


class Theme(StrEnum):
    DARK = "dark"
    LIGHT = "light"

    @property
    def opposite(self) -> Theme:
        return Theme.LIGHT if self is Theme.DARK else Theme.DARK


class ThemeManager(QObject):
    """Holds the current theme and applies it to the whole application."""

    theme_changed = Signal(str)

    def __init__(self, application: QApplication, theme: Theme = Theme.DARK) -> None:
        super().__init__(application)
        self._application = application
        self._theme = theme
        self._load(theme)

    @property
    def theme(self) -> Theme:
        return self._theme

    def apply(self, theme: Theme) -> None:
        if theme is self._theme:
            return
        self._load(theme)
        self._theme = theme
        self.theme_changed.emit(theme.value)

    def toggle(self) -> None:
        self.apply(self._theme.opposite)

    def _load(self, theme: Theme) -> None:
        self._application.setStyleSheet(
            (STYLES_DIR / f"{theme.value}.qss").read_text(encoding="utf-8")
        )
