"""SQLite engine creation and schema setup."""

from __future__ import annotations

import logging
import sqlite3
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import URL, Engine, create_engine, event
from sqlalchemy.engine import Connection
from sqlalchemy.exc import SQLAlchemyError

from app.config import AppConfig
from app.core.exceptions import DatabaseError
from app.database.seed_data import seed_defaults
from app.database.session import create_session_factory, session_scope

logger = logging.getLogger(__name__)
MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"


def create_sqlite_engine(database_path: Path) -> Engine:
    """Create an engine with foreign keys enforced and fully transactional DDL."""
    # Errors end up in the log file, which must not hold anyone's amounts or notes.
    engine = create_engine(URL.create("sqlite", database=str(database_path)), hide_parameters=True)

    @event.listens_for(engine, "connect")
    def _on_connect(dbapi_connection: sqlite3.Connection, _record: object) -> None:
        # The driver would otherwise run DDL outside transactions, so a failed migration
        # could leave half its tables behind. SQLAlchemy issues BEGIN itself, below.
        dbapi_connection.isolation_level = None
        dbapi_connection.execute("PRAGMA foreign_keys = ON")
        dbapi_connection.execute("PRAGMA journal_mode = WAL")
        dbapi_connection.execute("PRAGMA busy_timeout = 5000")

    @event.listens_for(engine, "begin")
    def _on_begin(connection: Connection) -> None:
        connection.exec_driver_sql("BEGIN")

    return engine


def known_revisions() -> set[str]:
    """Every schema version that this version of the app can read."""
    return {script.revision for script in ScriptDirectory(str(MIGRATIONS_DIR)).walk_revisions()}


def run_migrations(engine: Engine) -> None:
    """Upgrade the database to the newest schema.

    Raises ``DatabaseError`` without touching a database made by a newer version of the app.
    """
    config = Config()
    # Config files treat % as special, and it is legal in Windows paths.
    config.set_main_option("script_location", str(MIGRATIONS_DIR).replace("%", "%%"))
    with engine.connect() as connection:
        if not known_revisions().issuperset(
            MigrationContext.configure(connection).get_current_heads()
        ):
            raise DatabaseError(
                "Your data was last used with a newer version of the app. Install that version "
                "or a later one to open it. Nothing was changed."
            )
        connection.rollback()  # Looking began a transaction, and the migrations need their own.
        config.attributes["connection"] = connection
        command.upgrade(config, "head")


def initialize_database(config: AppConfig) -> Engine:
    """Create, migrate and seed the database as needed. Safe to call on every launch."""
    config.ensure_directories()
    engine = create_sqlite_engine(config.database_path)
    try:
        run_migrations(engine)
        with session_scope(create_session_factory(engine)) as session:
            created = seed_defaults(session)
    except DatabaseError:
        engine.dispose()
        raise
    except (SQLAlchemyError, sqlite3.Error) as exc:
        engine.dispose()
        raise DatabaseError(f"Could not prepare the database at {config.database_path}") from exc
    logger.info("Database ready at %s (%d default rows added)", config.database_path, created)
    return engine
