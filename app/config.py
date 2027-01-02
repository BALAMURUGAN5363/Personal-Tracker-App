"""Runtime configuration: where PersonalPulse keeps its files.

The data directory is chosen in this order:

1. an explicit ``data_dir`` argument (tests, ``--data-dir``)
2. the ``PERSONALPULSE_DATA_DIR`` environment variable
3. ``%LOCALAPPDATA%/PersonalPulse`` (or the XDG data directory when not on Windows)

Demo mode always uses a ``demo`` subdirectory, so it can never touch real data.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from app.core.constants import APP_NAME, DATABASE_FILENAME

ENV_DATA_DIR = "PERSONALPULSE_DATA_DIR"
ENV_DEMO = "PERSONALPULSE_DEMO"
DEMO_DIR = "demo"
_TRUTHY = {"1", "true", "yes", "on"}


@dataclass(frozen=True, slots=True)
class AppConfig:
    """Resolved locations for all runtime files."""

    data_dir: Path
    demo_mode: bool = False

    @property
    def database_path(self) -> Path:
        return self.data_dir / DATABASE_FILENAME

    @property
    def backups_dir(self) -> Path:
        return self.data_dir / "backups"

    @property
    def exports_dir(self) -> Path:
        return self.data_dir / "exports"

    @property
    def receipts_dir(self) -> Path:
        return self.data_dir / "receipts"

    @property
    def logs_dir(self) -> Path:
        return self.data_dir / "logs"

    def with_demo(self, demo_mode: bool) -> AppConfig:
        """The same place with demo mode switched on or off."""
        if demo_mode == self.demo_mode:
            return self
        folder = self.data_dir / DEMO_DIR if demo_mode else self.data_dir.parent
        return AppConfig(data_dir=folder, demo_mode=demo_mode)

    def ensure_directories(self) -> None:
        """Create the data directory and its subdirectories if they are missing."""
        for directory in (
            self.data_dir,
            self.backups_dir,
            self.exports_dir,
            self.receipts_dir,
            self.logs_dir,
        ):
            directory.mkdir(parents=True, exist_ok=True)


def _default_data_dir() -> Path:
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        return Path(local_app_data) / APP_NAME
    if os.name == "nt":
        return Path.home() / "AppData" / "Local" / APP_NAME
    xdg = os.environ.get("XDG_DATA_HOME")
    return (Path(xdg) if xdg else Path.home() / ".local" / "share") / APP_NAME


def load_config(data_dir: str | Path | None = None, demo_mode: bool | None = None) -> AppConfig:
    """Build the configuration from arguments, then environment, then defaults."""
    if demo_mode is None:
        demo_mode = os.environ.get(ENV_DEMO, "").strip().lower() in _TRUTHY
    chosen = data_dir or os.environ.get(ENV_DATA_DIR)
    root = Path(chosen).expanduser().resolve() if chosen else _default_data_dir()
    return AppConfig(data_dir=root / DEMO_DIR if demo_mode else root, demo_mode=demo_mode)
