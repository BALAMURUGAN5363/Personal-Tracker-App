"""Opening files and folders with whatever the computer uses for them."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices

from app.core.exceptions import NotFoundError


def open_path(path: Path) -> None:
    if not path.exists():
        raise NotFoundError(f"{path} is no longer there")
    if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
        raise NotFoundError(f"No program on this computer opens {path.name}")
