"""Making, keeping and restoring backups."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QCheckBox, QFileDialog, QFormLayout, QHBoxLayout, QSpinBox

from app import labels
from app.schemas.system import BackupRead, RestoreResult
from app.services.system import SystemServices
from app.ui.components.confirmation_dialog import confirm
from app.ui.components.files import open_path
from app.ui.components.job_panel import JobPanel
from app.ui.components.record_table import RecordTable, TableColumn
from app.ui.pages.planning_page import action_row, button
from app.ui.pages.tabbed_page import SystemView
from app.ui.styles.tokens import Tokens
from app.workers.backup_worker import BackupWorker, RestoreWorker

_COLUMNS: list[TableColumn[BackupRead]] = [
    TableColumn("Made", 200, lambda b: labels.format_moment(b.created_at)),
    TableColumn("Kind", 160, lambda b: labels.BACKUP_KIND[b.kind]),
    TableColumn("Size", 90, lambda b: labels.format_size(b.size_bytes), is_amount=True),
    TableColumn("File", 360, lambda b: b.path.name),
]
_KEEP = (("keep_daily", "Days"), ("keep_weekly", "Weeks"), ("keep_monthly", "Months"))


class BackupView(SystemView[SystemServices]):
    # Everything on screen is out of date after a restore.
    restored = Signal()

    def __init__(self, services: SystemServices, tokens: Tokens) -> None:
        super().__init__(services, tokens)
        self.job = JobPanel()
        self.backup_button = button("Back up now", self.back_up, primary=True)
        now = self._add_section(
            "Back up", button("Open folder", self.open_folder), self.backup_button
        )
        now.addWidget(
            self._hint(
                f"Backups are kept in {services.backups.folder}. They hold everything and are "
                "not encrypted. Copy one to another drive now and then, because a broken disk "
                "takes the backups on it with it."
            )
        )
        now.addWidget(self.job)

        automatic = self._add_section("Automatic backups")
        self.daily = QCheckBox("Back up once a day, when the app is open")
        automatic.addWidget(self.daily)
        keep = QFormLayout()
        keep.setHorizontalSpacing(16)
        keep.setVerticalSpacing(8)
        self.keep: dict[str, QSpinBox] = {}
        row = QHBoxLayout()
        row.setSpacing(10)
        for key, name in _KEEP:
            box = QSpinBox()
            box.setRange(0, 365)
            box.setPrefix(f"{name}: ")
            box.setMinimumWidth(120)
            box.setAccessibleName(f"{name} to keep")
            # Applies when typing has ended, so that “1” on the way to “14” deletes nothing.
            box.setKeyboardTracking(False)
            self.keep[key] = box
            row.addWidget(box)
        row.addStretch(1)
        keep.addRow("Keep the latest of", row)
        automatic.addLayout(keep)
        self.automatic_hint = self._hint()
        automatic.addWidget(self.automatic_hint)

        saved = self._add_section(
            "Saved backups", button("Restore another file", self.restore_file)
        )
        self.table = RecordTable(_COLUMNS, "No backups yet")
        self.restore_button = button("Restore", self.restore_selected)
        self.delete_button = button("Delete", self.delete_selected)
        saved.addWidget(self.table)
        saved.addLayout(
            action_row(
                self._hint(
                    "Restoring replaces everything in the app. What is there now is backed up "
                    "first. Your PIN stays as it is."
                ),
                (self.delete_button, self.restore_button),
            )
        )
        self.content.addStretch(1)

        self.daily.toggled.connect(lambda on: self._save(backup_daily=on))
        for key, box in self.keep.items():
            box.valueChanged.connect(lambda value, name=key: self._save(**{name: value}))
        self.table.selection_changed.connect(self._show_selection)
        self.job.failed.connect(self.failed)
        self.job.busy_changed.connect(self._show_selection)
        self._show_selection()

    def refresh(self) -> None:
        preferences = self._services.settings.preferences()
        for widget in (self.daily, *self.keep.values()):
            widget.blockSignals(True)
        self.daily.setChecked(preferences.backup_daily)
        for key, box in self.keep.items():
            box.setValue(getattr(preferences, key))
            box.setEnabled(preferences.backup_daily)
        for widget in (self.daily, *self.keep.values()):
            widget.blockSignals(False)
        self.automatic_hint.setText(
            "Automatic backups are off in demo mode."
            if self._services.config.demo_mode
            else "Older automatic backups are deleted after the next one is made. The ones you "
            "make yourself are never deleted."
        )
        self.table.set_records(self._services.backups.backups(), key=lambda b: b.path)

    def _save(self, **changes: object) -> None:
        self._run(lambda: self._services.settings.update(**changes), "Saved")

    def _show_selection(self) -> None:
        busy = self.job.is_busy
        self.backup_button.setDisabled(busy)
        for item in (self.restore_button, self.delete_button):
            item.setEnabled(self.table.current() is not None and not busy)

    def open_folder(self) -> None:
        self._attempt(lambda: open_path(self._services.backups.folder))

    def back_up(self) -> None:
        self.job.run(BackupWorker(self._services.backups), self._on_backed_up)

    def _on_backed_up(self, backup: BackupRead) -> None:
        self.changed.emit(f"Backup made and checked: {backup.path.name}", False)

    def delete_selected(self) -> None:
        backup = self.table.current()
        if backup is not None and confirm(
            self, f"Delete the backup of {labels.format_moment(backup.created_at)}?", "Delete"
        ):
            self._run(
                lambda: self._services.backups.delete(backup.path, confirmed=True),
                "Backup deleted",
            )

    def restore_selected(self) -> None:
        backup = self.table.current()
        if backup is not None:
            self.restore(backup.path, f"the backup of {labels.format_moment(backup.created_at)}")

    def restore_file(self) -> None:
        chosen, _filter = QFileDialog.getOpenFileName(
            self, "Restore a backup", str(self._services.backups.folder), "Backups (*.db)"
        )
        if chosen:
            self.restore(Path(chosen), Path(chosen).name)

    def restore(self, path: Path, name: str) -> None:
        if confirm(
            self,
            f"Replace everything in the app with {name}? What is there now is backed up first.",
            "Restore",
        ):
            self.job.run(
                RestoreWorker(self._services.backups, path),
                self._on_restored,
                wait_title="Restoring",
            )

    def _on_restored(self, _result: RestoreResult) -> None:
        self.restored.emit()
