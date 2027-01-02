"""Saving a file whole or not at all, and keeping text from acting as a formula."""

from __future__ import annotations

import os
import re
import tempfile
from collections.abc import Callable
from pathlib import Path

from app.core.exceptions import ReportError

# Control characters that no spreadsheet or PDF can hold.
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


def clean_text(text: str) -> str:
    return _CONTROL.sub("", text)


def csv_text(text: str) -> str:
    """Text a spreadsheet will show as it is. A CSV cell starting with ``=`` would be run."""
    text = clean_text(text)
    return f"'{text}" if text.startswith(_FORMULA_START) else text


def free_path(path: Path) -> Path:
    """``path``, or ``name (2)`` and so on if something is there, so nothing is replaced."""
    candidate, number = path, 2
    while candidate.exists():
        candidate = path.with_name(f"{path.stem} ({number}){path.suffix}")
        number += 1
    return candidate


def save_whole(path: Path, write: Callable[[Path], None]) -> int:
    """Write beside ``path``, then rename, so a failure leaves no half-written file."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        handle, name = tempfile.mkstemp(dir=path.parent, prefix=".saving-", suffix=path.suffix)
        os.close(handle)
        part = Path(name)
        try:
            write(part)
            os.replace(part, path)
        finally:
            part.unlink(missing_ok=True)
        return path.stat().st_size
    except OSError as exc:
        reason = exc.strerror or str(exc)
        raise ReportError(f"Could not save {path.name} in {path.parent}: {reason}") from exc
