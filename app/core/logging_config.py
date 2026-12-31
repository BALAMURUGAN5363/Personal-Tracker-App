"""Application logging: a rotating file plus the console."""

from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

LOG_FILENAME = "personal_pulse.log"
_FORMAT = "%(asctime)s %(levelname)-8s %(name)s: %(message)s"
_HANDLER_PREFIX = "personalpulse-"


def configure_logging(logs_dir: Path, level: int = logging.INFO) -> Path:
    """Attach the handlers, replacing any from an earlier call. Returns the log path."""
    logs_dir.mkdir(parents=True, exist_ok=True)
    log_path = logs_dir / LOG_FILENAME
    root = logging.getLogger()
    for handler in list(root.handlers):
        if (handler.get_name() or "").startswith(_HANDLER_PREFIX):
            root.removeHandler(handler)
            handler.close()

    handlers: list[logging.Handler] = [
        RotatingFileHandler(log_path, maxBytes=1_000_000, backupCount=5, encoding="utf-8")
    ]
    # A windowed Windows build has no console, so stderr is None there.
    if sys.stderr is not None:
        handlers.append(logging.StreamHandler())
    for index, handler in enumerate(handlers):
        handler.set_name(f"{_HANDLER_PREFIX}{index}")
        handler.setFormatter(logging.Formatter(_FORMAT))
        root.addHandler(handler)
    root.setLevel(level)
    return log_path
