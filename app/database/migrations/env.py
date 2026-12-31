"""Alembic environment, shared by the app at startup and the ``alembic`` command."""

from __future__ import annotations

from logging.config import fileConfig

from alembic import context
from sqlalchemy.engine import Connection

import app.models  # noqa: F401  (registers every table)
from app.config import load_config
from app.core.exceptions import DatabaseError
from app.database.base import Base


def _run(connection: Connection) -> None:
    # SQLite changes a table by copying and dropping it. With foreign keys on, the drop
    # would cascade into child rows, so they are off here and checked before committing.
    # The pragma has no effect inside a transaction, hence the raw driver connection.
    driver = connection.connection.driver_connection
    assert driver is not None
    driver.execute("PRAGMA foreign_keys = OFF")
    try:
        context.configure(
            connection=connection,
            target_metadata=Base.metadata,
            render_as_batch=True,
            compare_type=True,
            # Alembic assumes SQLite cannot do this; app/database/engine.py makes it work.
            transactional_ddl=True,
        )
        with context.begin_transaction():
            context.run_migrations()
            if connection.exec_driver_sql("PRAGMA foreign_key_check").first() is not None:
                raise DatabaseError("Migration would leave rows pointing at missing records")
    finally:
        if connection.in_transaction():
            connection.rollback()
        driver.execute("PRAGMA foreign_keys = ON")


def _run_from_command_line() -> None:
    from app.database.engine import create_sqlite_engine

    if context.config.config_file_name is not None:
        fileConfig(context.config.config_file_name, disable_existing_loggers=False)
    app_config = load_config()
    app_config.ensure_directories()
    engine = create_sqlite_engine(app_config.database_path)
    with engine.connect() as connection:
        _run(connection)
    engine.dispose()


if context.is_offline_mode():
    raise SystemExit("Offline SQL generation is not supported")

supplied = context.config.attributes.get("connection")
if supplied is not None:
    _run(supplied)
else:
    _run_from_command_line()
