"""Covers the whole window until the PIN is entered."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QLabel, QVBoxLayout, QWidget

from app.core.constants import APP_NAME
from app.core.exceptions import PersonalPulseError
from app.services.system.settings_service import SettingsService
from app.ui.dialogs.pin_dialog import pin_edit
from app.ui.pages.planning_page import button


class LockPage(QWidget):
    unlocked = Signal()

    def __init__(self, settings: SettingsService) -> None:
        super().__init__()
        self._settings = settings
        outer = QVBoxLayout(self)
        outer.setAlignment(Qt.AlignmentFlag.AlignCenter)
        card = QFrame()
        card.setObjectName("card")
        card.setFixedWidth(340)
        layout = QVBoxLayout(card)
        layout.setContentsMargins(28, 24, 28, 24)
        layout.setSpacing(12)
        title = QLabel(APP_NAME)
        title.setObjectName("pageTitle")
        hint = QLabel("Enter your PIN to open the app.")
        hint.setObjectName("hint")
        self.pin = pin_edit("PIN")
        self.error = QLabel()
        self.error.setObjectName("errorText")
        self.error.setWordWrap(True)
        self.error.hide()
        for widget in (title, hint, self.pin, self.error):
            layout.addWidget(widget)
        layout.addWidget(button("Unlock", self.unlock, primary=True))
        outer.addWidget(card)
        self.pin.returnPressed.connect(self.unlock)

    def prepare(self) -> None:
        self.pin.clear()
        self.error.hide()
        self.pin.setFocus()

    def unlock(self) -> None:
        try:
            self._settings.check_pin(self.pin.text())
        except PersonalPulseError as exc:
            self.error.setText(str(exc))
            self.error.show()
            self.pin.clear()
            self.pin.setFocus()
            return
        self.pin.clear()
        self.unlocked.emit()
