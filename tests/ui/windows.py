"""Closing test windows for good."""

from __future__ import annotations

from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QWidget


def destroy(window: QWidget) -> None:
    """Delete a window now. Left to the event loop, windows pile up and slow every test."""
    window.close()
    window.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
