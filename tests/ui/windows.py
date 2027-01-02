"""Closing test windows for good, and waiting for their background jobs."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QCoreApplication, QEvent, QEventLoop, QTimer
from PySide6.QtWidgets import QWidget


def destroy(window: QWidget) -> None:
    """Delete a window now. Left to the event loop, windows pile up and slow every test."""
    window.close()
    window.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)


def wait_until(is_done: Callable[[], bool], timeout_ms: int = 15_000) -> None:
    """Run the event loop until ``is_done``.

    ``QTest.qWait`` cannot be used here, because it keeps Python's lock and so stops the very
    thread that the test is waiting for.
    """
    for _ in range(timeout_ms // 10):
        if is_done():
            return
        loop = QEventLoop()
        QTimer.singleShot(10, loop.quit)
        loop.exec()
    raise AssertionError("The background job did not finish in time")
