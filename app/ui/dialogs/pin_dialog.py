"""Setting, changing and removing the PIN."""

from __future__ import annotations

from PySide6.QtWidgets import QLabel, QLineEdit, QWidget

from app.core.exceptions import ValidationError
from app.services.system.settings_service import SettingsService
from app.ui.dialogs.form_dialog import FormDialog


def pin_edit(name: str) -> QLineEdit:
    edit = QLineEdit()
    edit.setEchoMode(QLineEdit.EchoMode.Password)
    edit.setMaxLength(12)
    edit.setAccessibleName(name)
    return edit


class PinDialog(FormDialog):
    def __init__(self, settings: SettingsService, parent: QWidget | None = None) -> None:
        self._has_pin = settings.has_pin
        super().__init__("Change PIN" if self._has_pin else "Set a PIN", parent)
        self._settings = settings
        self.current = pin_edit("Current PIN")
        self.new = pin_edit("New PIN")
        self.again = pin_edit("New PIN again")
        if self._has_pin:
            self.form.addRow("Current PIN", self.current)
        self.form.addRow("New PIN", self.new)
        self.form.addRow("New PIN again", self.again)
        hint = QLabel("4 to 12 digits")
        hint.setObjectName("hint")
        self.form.addRow("", hint)

    def _submit(self) -> tuple[str, bool]:
        if self.new.text() != self.again.text():
            raise ValidationError("The two new PINs are not the same", field="pin")
        self._settings.set_pin(self.new.text(), current=self.current.text())
        return ("PIN changed" if self._has_pin else "PIN set"), False


class RemovePinDialog(FormDialog):
    def __init__(self, settings: SettingsService, parent: QWidget | None = None) -> None:
        super().__init__("Remove PIN", parent)
        self._settings = settings
        self.current = pin_edit("Current PIN")
        self.form.addRow("Current PIN", self.current)
        self.save.setText("Remove PIN")

    def _submit(self) -> tuple[str, bool]:
        self._settings.remove_pin(self.current.text())
        return "PIN removed", False
