"""Session creation and transaction handling."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import Engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from app.core.exceptions import DatabaseError

logger = logging.getLogger(__name__)


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, expire_on_commit=False)


@contextmanager
def session_scope(factory: sessionmaker[Session]) -> Iterator[Session]:
    """Commit on success, roll back on any error, always close.

    A full disk, a read-only file or a database locked by another program is reported as a
    ``DatabaseError``, which every page and dialog can show.
    """
    try:
        with factory() as session, session.begin():
            yield session
    except OperationalError as exc:
        logger.exception("The database could not be written")
        raise DatabaseError(
            "Nothing was saved, because the database could not be written. Check that the disk "
            "is not full and that no other program is using the database, then try again."
        ) from exc
