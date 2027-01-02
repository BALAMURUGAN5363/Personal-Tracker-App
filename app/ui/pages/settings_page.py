"""The Settings section: preferences, backups and the change history."""

from __future__ import annotations

from PySide6.QtCore import Signal

from app.services.system import SystemServices
from app.ui.components.inputs import ChoiceBox
from app.ui.dialogs.pin_dialog import PinDialog, RemovePinDialog
from app.ui.pages.audit_view import AuditView
from app.ui.pages.backup_view import BackupView
from app.ui.pages.planning_page import button
from app.ui.pages.tabbed_page import SystemView, TabbedPage
from app.ui.theme_manager import Theme, ThemeManager


class GeneralView(SystemView[SystemServices]):
    lock_requested = Signal()
    # Whether to open the demo data, or else the user's own.
    demo_requested = Signal(bool)

    def __init__(self, services: SystemServices, theme_manager: ThemeManager) -> None:
        super().__init__(services, theme_manager.theme.tokens)
        self._theme_manager = theme_manager
        self.theme = ChoiceBox([("Dark", Theme.DARK), ("Light", Theme.LIGHT)])
        self.theme.setAccessibleName("Theme")
        look = self._add_section("Theme", self.theme)
        look.addWidget(self._hint("Kept for the next time you open the app."))

        self.lock_button = button("Lock now", self.lock_requested.emit)
        self.lock_button.setToolTip("Lock now (Ctrl+L)")
        self.remove_button = button("Remove PIN", self.remove_pin)
        self.pin_button = button("Set a PIN", self.set_pin, primary=True)
        lock = self._add_section("PIN lock", self.lock_button, self.remove_button, self.pin_button)
        self.pin_state = self._hint()
        lock.addWidget(self.pin_state)
        lock.addWidget(
            self._hint(
                "The PIN keeps others out of this window. It does not encrypt your data: "
                "someone who can open your files can still read the database, the backups and "
                "the reports. If you forget it, start the app once with --reset-pin."
            )
        )

        demo_mode = services.config.demo_mode
        self.demo_button = button(
            "Return to my data" if demo_mode else "Open demo mode",
            lambda: self.demo_requested.emit(not demo_mode),
        )
        demo = self._add_section("Demo mode", self.demo_button)
        demo.addWidget(
            self._hint(
                "You are looking at made-up data. Your own is untouched."
                if demo_mode
                else "Shows the app with made-up data in a separate database, for trying things "
                "out or showing it to someone. Your own data is not touched, and the app opens "
                "with it again next time."
            )
        )
        self.content.addStretch(1)
        self.theme.currentIndexChanged.connect(lambda: theme_manager.apply(self.theme.value()))
        theme_manager.theme_changed.connect(self._show_theme)
        self._show_theme()

    def refresh(self) -> None:
        has_pin = self._services.settings.has_pin
        self.pin_state.setText(
            "On. The app asks for it each time it starts." if has_pin else "Off."
        )
        self.pin_button.setText("Change PIN" if has_pin else "Set a PIN")
        self.lock_button.setVisible(has_pin)
        self.remove_button.setVisible(has_pin)

    def set_pin(self) -> PinDialog:
        return self._open(PinDialog(self._services.settings, self))

    def remove_pin(self) -> RemovePinDialog:
        return self._open(RemovePinDialog(self._services.settings, self))

    def _show_theme(self) -> None:
        self.theme.blockSignals(True)
        self.theme.set_value(self._theme_manager.theme)
        self.theme.blockSignals(False)


class SettingsPage(TabbedPage):
    def __init__(self, title: str, services: SystemServices, theme_manager: ThemeManager) -> None:
        tokens = theme_manager.theme.tokens
        self.general = GeneralView(services, theme_manager)
        self.backups = BackupView(services, tokens)
        self.audit = AuditView(services, tokens)
        super().__init__(
            title,
            {"General": self.general, "Backup": self.backups, "Change history": self.audit},
            theme_manager,
        )
