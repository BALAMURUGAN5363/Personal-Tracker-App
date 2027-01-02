"""Writes the history of every change to the audit log."""

from __future__ import annotations

from datetime import date, datetime, time
from typing import Any

from sqlalchemy.orm import Session

from app.core.constants import AuditAction
from app.database.base import Base
from app.models import AuditLog

type Snapshot = dict[str, Any]


def column_values(row: Base) -> Snapshot:
    """Every stored value of a row except when it was last touched."""
    return {c.key: getattr(row, c.key) for c in row.__table__.columns if c.key != "updated_at"}


def record_audit(
    session: Session,
    action: AuditAction,
    entity_type: str,
    entity_id: int | str,
    old: Snapshot | None,
    new: Snapshot | None,
) -> None:
    session.add(
        AuditLog(
            action=action,
            entity_type=entity_type,
            entity_id=str(entity_id),
            old_values=_json(old),
            new_values=_json(new),
        )
    )


def _json(values: Snapshot | None) -> Snapshot | None:
    if values is None:
        return None
    return {
        key: value.isoformat() if isinstance(value, (date, datetime, time)) else value
        for key, value in values.items()
    }
