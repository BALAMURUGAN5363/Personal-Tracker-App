"""What every background job has in common."""

from __future__ import annotations

import logging
from typing import Any

from PySide6.QtCore import QObject, QThread, Signal

from app.core.exceptions import PersonalPulseError

logger = logging.getLogger(__name__)
# Held here so that a running thread is never garbage collected, which would crash Qt.
_RUNNING: set[Worker] = set()


class Worker(QThread):
    """Runs :meth:`_work` on its own thread.

    Connect the signals only to methods of Qt objects. Those run on the window's thread,
    while a plain function or lambda could run on this one.
    """

    progressed = Signal(int, str)
    succeeded = Signal(object)
    failed = Signal(str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.finished.connect(self._forget)

    def begin(self) -> None:
        _RUNNING.add(self)
        self.start()

    def _work(self) -> Any:
        raise NotImplementedError

    def _report(self, percent: int, step: str) -> None:
        self.progressed.emit(percent, step)

    def run(self) -> None:
        try:
            result = self._work()
        except PersonalPulseError as exc:
            logger.warning("%s failed: %s", type(self).__name__, exc)
            self.failed.emit(str(exc))
        except Exception:
            logger.exception("%s failed", type(self).__name__)
            self.failed.emit("Something went wrong. The details are in the log file.")
        else:
            self.succeeded.emit(result)

    def _forget(self) -> None:
        _RUNNING.discard(self)


def finish_running() -> None:
    """Wait for every job, so that closing the app cannot cut one short."""
    for worker in list(_RUNNING):
        worker.wait()
        _RUNNING.discard(worker)
