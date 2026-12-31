from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.config import AppConfig, load_config
from app.database.engine import initialize_database
from app.database.session import create_session_factory

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture(autouse=True)
def isolated_data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """No test may reach the real data directory, even by accident."""
    data_dir = tmp_path / "data"
    monkeypatch.setenv("PERSONALPULSE_DATA_DIR", str(data_dir))
    monkeypatch.delenv("PERSONALPULSE_DEMO", raising=False)
    return data_dir


@pytest.fixture
def config() -> AppConfig:
    return load_config()


@pytest.fixture
def engine(config: AppConfig) -> Iterator[Engine]:
    """A migrated and seeded database file."""
    engine = initialize_database(config)
    yield engine
    engine.dispose()


@pytest.fixture
def factory(engine: Engine) -> sessionmaker[Session]:
    return create_session_factory(engine)
