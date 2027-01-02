"""Shows how far a background job is, and hands its result back to the page."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import QDialog, QLabel, QProgressBar, QVBoxLayout, QWidget

from app.workers.base import Worker


class _WaitDialog(QDialog):
    """Keeps the rest of the app out of reach while the data is being replaced."""

    def __init__(self, title: str, parent: QWidget) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setWindowFlag(Qt.WindowType.WindowCloseButtonHint, False)
        self.setMinimumWidth(380)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        self.step = QLabel()
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        layout.addWidget(self.step)
        layout.addWidget(self.bar)

    def reject(self) -> None:
        """Esc does nothing. The job ends by itself."""

    def closeEvent(self, event: QCloseEvent) -> None:
        event.ignore()


class JobPanel(QWidget):
    """Runs one job at a time. Hidden while there is none."""

    failed = Signal(str)
    busy_changed = Signal(bool)

    def __init__(self) -> None:
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.step = QLabel()
        self.step.setObjectName("hint")
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        layout.addWidget(self.step)
        layout.addWidget(self.bar)
        self._worker: Worker | None = None
        self._done: Callable[[Any], None] | None = None
        self._dialog: _WaitDialog | None = None
        self.hide()

    @property
    def is_busy(self) -> bool:
        return self._worker is not None

    def run(
        self, worker: Worker, done: Callable[[Any], None], *, wait_title: str | None = None
    ) -> bool:
        """Start ``worker`` and call ``done`` with its result. Ignored while one is running.

        With ``wait_title`` a dialog blocks the app until the job is over.
        """
        if self._worker is not None:
            return False
        self._worker, self._done = worker, done
        # These slots belong to a widget, so Qt runs them on the window's thread.
        worker.progressed.connect(self._on_progress)
        worker.succeeded.connect(self._on_succeeded)
        worker.failed.connect(self._on_failed)
        self._on_progress(0, "Starting")
        if wait_title is None:
            self.show()
        else:
            self._dialog = _WaitDialog(wait_title, self.window())
            self._dialog.open()
        self.busy_changed.emit(True)
        worker.begin()
        return True

    def _on_progress(self, percent: int, step: str) -> None:
        for shown in (self, self._dialog):
            if shown is not None:
                shown.bar.setValue(percent)
                shown.step.setText(f"{step}…")

    def _on_succeeded(self, result: object) -> None:
        done = self._done
        self._finish()
        if done is not None:
            done(result)

    def _on_failed(self, message: str) -> None:
        self._finish()
        self.failed.emit(message)

    def _finish(self) -> None:
        self._worker = self._done = None
        self.hide()
        if self._dialog is not None:
            self._dialog.hide()
            self._dialog.deleteLater()
            self._dialog = None
        self.busy_changed.emit(False)
