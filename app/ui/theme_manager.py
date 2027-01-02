"""Loads and applies the dark and light Qt style sheets."""

from __future__ import annotations

from enum import StrEnum
from pathlib import Path

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication

from app.ui.styles.tokens import DARK, LIGHT, Tokens

STYLES_DIR = Path(__file__).resolve().parent / "styles"
ICON_PATH = STYLES_DIR.with_name("assets") / "personal_pulse.ico"


class Theme(StrEnum):
    DARK = "dark"
    LIGHT = "light"

    @property
    def tokens(self) -> Tokens:
        return DARK if self is Theme.DARK else LIGHT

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
        self._application.setPalette(_palette(theme.tokens))
        sheet = (STYLES_DIR / f"{theme.value}.qss").read_text(encoding="utf-8")
        # Qt would look for relative image paths in the current directory.
        self._application.setStyleSheet(sheet.replace("@styles", STYLES_DIR.as_posix()))


def _palette(tokens: Tokens) -> QPalette:
    """Colours for what the style sheet leaves to Qt, such as menus and the calendar."""
    role = QPalette.ColorRole
    palette = QPalette()
    for target, colour in {
        role.Window: tokens.window,
        role.Base: tokens.surface,
        role.AlternateBase: tokens.window,
        role.Button: tokens.surface,
        role.WindowText: tokens.text,
        role.Text: tokens.text,
        role.ButtonText: tokens.text,
        role.PlaceholderText: tokens.text_muted,
        role.Highlight: tokens.selection,
        role.HighlightedText: tokens.text,
        role.Link: tokens.accent,
    }.items():
        palette.setColor(target, QColor(colour))
    for target in (role.Text, role.ButtonText, role.WindowText):
        palette.setColor(QPalette.ColorGroup.Disabled, target, QColor(tokens.text_muted))
    return palette
