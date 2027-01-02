from __future__ import annotations

import os
import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from sqlalchemy import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.config import AppConfig, load_config
from app.database.engine import create_sqlite_engine, initialize_database
from app.database.session import create_session_factory
from app.services.finance import FinanceServices, create_finance_services
from app.services.health import HealthServices, create_health_services
from app.services.system import SystemServices, create_system_services
from tests.ledger import Ledger

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture(autouse=True)
def isolated_data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """No test may reach the real data directory, even by accident."""
    data_dir = tmp_path / "data"
    monkeypatch.setenv("PERSONALPULSE_DATA_DIR", str(data_dir))
    monkeypatch.delenv("PERSONALPULSE_DEMO", raising=False)
    return data_dir


@pytest.fixture(scope="session")
def qt_app() -> QApplication:
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    assert isinstance(app, QApplication)
    return app


@pytest.fixture
def config() -> AppConfig:
    return load_config()


@pytest.fixture(scope="session")
def prepared_database(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Migrated and seeded once, then copied, because migrating is the slow part."""
    config = load_config(tmp_path_factory.mktemp("prepared"))
    initialize_database(config).dispose()
    return config.database_path


@pytest.fixture
def engine(config: AppConfig, prepared_database: Path) -> Iterator[Engine]:
    """A migrated and seeded database file."""
    config.ensure_directories()
    shutil.copyfile(prepared_database, config.database_path)
    engine = create_sqlite_engine(config.database_path)
    yield engine
    engine.dispose()


@pytest.fixture
def factory(engine: Engine) -> sessionmaker[Session]:
    return create_session_factory(engine)


@pytest.fixture
def finance(factory: sessionmaker[Session]) -> FinanceServices:
    return create_finance_services(factory)


@pytest.fixture
def health(factory: sessionmaker[Session]) -> HealthServices:
    return create_health_services(factory)


@pytest.fixture
def system(
    config: AppConfig, engine: Engine, finance: FinanceServices, health: HealthServices
) -> SystemServices:
    return create_system_services(config, engine, finance, health)


@pytest.fixture
def ledger(finance: FinanceServices) -> Ledger:
    return Ledger(finance)
