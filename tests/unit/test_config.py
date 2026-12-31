from __future__ import annotations

from pathlib import Path

import pytest

from app.config import load_config


def test_defaults_to_local_app_data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PERSONALPULSE_DATA_DIR")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    config = load_config()
    assert config.data_dir == tmp_path / "PersonalPulse"
    assert config.database_path == tmp_path / "PersonalPulse" / "personal_tracker.db"


def test_argument_beats_environment(tmp_path: Path) -> None:
    assert load_config(tmp_path / "chosen").data_dir == (tmp_path / "chosen").resolve()


def test_demo_mode_never_shares_the_real_database(monkeypatch: pytest.MonkeyPatch) -> None:
    real = load_config()
    monkeypatch.setenv("PERSONALPULSE_DEMO", "1")
    demo = load_config()
    assert demo.demo_mode
    assert demo.database_path != real.database_path


def test_creates_every_directory() -> None:
    config = load_config()
    config.ensure_directories()
    created = {path.name for path in config.data_dir.iterdir()}
    assert created == {"backups", "exports", "receipts", "logs"}
