"""Upgrading the databases that people already have."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import BigInteger, Engine, inspect, text
from sqlalchemy.orm import Session, sessionmaker

from app.config import AppConfig
from app.core.exceptions import DatabaseError
from app.database.base import Base
from app.database.engine import (
    MIGRATIONS_DIR,
    create_sqlite_engine,
    initialize_database,
    known_revisions,
    run_migrations,
)
from app.database.session import session_scope
from tests.ledger import Ledger

REVISIONS = [s.revision for s in ScriptDirectory(str(MIGRATIONS_DIR)).walk_revisions()][::-1]
FIRST, NEWEST = REVISIONS[0], REVISIONS[-1]


def migrate(engine: Engine, revision: str, *, down: bool = False) -> None:
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS_DIR).replace("%", "%%"))
    with engine.connect() as connection:
        config.attributes["connection"] = connection
        (command.downgrade if down else command.upgrade)(config, revision)


def version(engine: Engine) -> str | None:
    with engine.connect() as connection:
        return MigrationContext.configure(connection).get_current_revision()


@pytest.fixture
def blank(tmp_path: Path) -> Iterator[Engine]:
    """A database file without any tables."""
    engine = create_sqlite_engine(tmp_path / "old.db")
    yield engine
    engine.dispose()


def test_history_is_one_line() -> None:
    scripts = ScriptDirectory(str(MIGRATIONS_DIR))
    assert scripts.get_heads() == [NEWEST]
    assert scripts.get_bases() == [FIRST]
    assert known_revisions() == set(REVISIONS)


def test_first_schema_upgrades_with_its_data(blank: Engine) -> None:
    migrate(blank, FIRST)
    with blank.begin() as connection:
        for statement in (
            "INSERT INTO accounts (id, name, account_type, currency, opening_balance_minor,"
            " include_in_total, is_active, sort_order)"
            " VALUES (1, 'Old Bank', 'bank', 'INR', 12345, 1, 1, 0)",
            "INSERT INTO finance_categories (id, name, category_type, is_system, is_active,"
            " sort_order, default_necessity)"
            " VALUES (1, 'Salary', 'income', 1, 1, 0, 'unclassified'),"
            " (2, 'Mine', 'income', 0, 1, 1, 'unclassified')",
            "INSERT INTO finance_transactions (id, transaction_date, transaction_type,"
            " amount_minor, title, account_id, category_id, necessity, justification, status)"
            " VALUES (1, '2026-01-05', 'income', 4000050, 'January', 1, 1, 'unclassified',"
            " 'needs_review', 'completed')",
        ):
            connection.execute(text(statement))
    run_migrations(blank)
    assert version(blank) == NEWEST
    with blank.connect() as connection:
        entry = connection.execute(
            text("SELECT amount_minor, title, account_id, category_id FROM finance_transactions")
        ).one()
        assert tuple(entry) == (4_000_050, "January", 1, 1)
        keys = connection.execute(
            text("SELECT system_key FROM finance_categories ORDER BY id")
        ).scalars()
        # Only the built-in category is recognised, not one the user made.
        assert list(keys) == ["salary", None]


@pytest.mark.parametrize("revision", REVISIONS)
def test_every_version_reaches_the_same_schema(blank: Engine, revision: str) -> None:
    migrate(blank, revision)
    run_migrations(blank)
    with blank.connect() as connection:
        context = MigrationContext.configure(connection, opts={"compare_type": True})
        assert compare_metadata(context, Base.metadata) == []


def test_each_step_can_be_taken_back(blank: Engine) -> None:
    migrate(blank, NEWEST)
    for previous in REVISIONS[-2::-1]:
        migrate(blank, previous, down=True)
        assert version(blank) == previous
    migrate(blank, "base", down=True)
    assert inspect(blank).get_table_names() == ["alembic_version"]
    run_migrations(blank)
    assert version(blank) == NEWEST


def test_running_again_changes_nothing(engine: Engine) -> None:
    before = version(engine)
    run_migrations(engine)
    assert version(engine) == before == NEWEST


def test_data_of_a_newer_version_is_refused_and_left_alone(
    config: AppConfig, factory: sessionmaker[Session], ledger: Ledger
) -> None:
    ledger.spend(1_000)
    with session_scope(factory) as session:
        session.execute(text("UPDATE alembic_version SET version_num = 'from_the_future'"))
    with pytest.raises(DatabaseError, match="newer version of the app"):
        initialize_database(config)
    with factory() as session:
        assert session.scalar(text("SELECT version_num FROM alembic_version")) == "from_the_future"
        assert session.scalar(text("SELECT count(*) FROM finance_transactions")) == 1


def test_amounts_are_whole_numbers_in_the_schema_and_in_the_file(
    factory: sessionmaker[Session], ledger: Ledger
) -> None:
    ledger.open_with(1_00, ledger.sbi)
    ledger.receive(33_333_33)
    ledger.spend(299_50)
    columns = [
        (table.name, column.name, column.type)
        for table in Base.metadata.sorted_tables
        for column in table.columns
        if column.name.endswith("_minor")
    ]
    assert len(columns) >= 10
    with factory() as session:
        for table, column, kind in columns:
            assert isinstance(kind, BigInteger), f"{table}.{column}"
            stored = session.execute(
                text(f"SELECT DISTINCT typeof({column}) FROM {table} WHERE {column} IS NOT NULL")
            ).scalars()
            assert set(stored) <= {"integer"}, f"{table}.{column}"


def test_a_database_that_cannot_be_written_is_explained(
    factory: sessionmaker[Session], ledger: Ledger, caplog: pytest.LogCaptureFixture
) -> None:
    with factory() as session:
        session.execute(text("PRAGMA query_only = ON"))
    with pytest.raises(DatabaseError, match="Nothing was saved"):
        ledger.spend(77_77, title="Secret gift")
    assert "could not be written" in caplog.text
    assert "Secret gift" not in caplog.text  # A log file is not the place for anyone's entries.
