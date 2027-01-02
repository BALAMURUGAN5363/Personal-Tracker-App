"""Queries for settings, the audit log and the export history. Callers own the session."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.constants import AuditAction
from app.models import AppSetting, AuditLog, ExportHistory


class SettingsRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def value(self, key: str) -> Any:
        row = self.session.get(AppSetting, key)
        return None if row is None else row.value

    def put(self, key: str, value: Any) -> None:
        row = self.session.get(AppSetting, key)
        if row is None:
            self.session.add(AppSetting(key=key, value=value))
        else:
            row.value = value

    def remove(self, key: str) -> None:
        row = self.session.get(AppSetting, key)
        if row is not None:
            self.session.delete(row)

    def audit(
        self, *, entity_type: str | None, action: AuditAction | None, offset: int, limit: int
    ) -> tuple[Sequence[AuditLog], int]:
        """Newest first, and how many there are in all."""
        conditions = []
        if entity_type is not None:
            conditions.append(AuditLog.entity_type == entity_type)
        if action is not None:
            conditions.append(AuditLog.action == action)
        total = self.session.scalar(select(func.count(AuditLog.id)).where(*conditions)) or 0
        rows = self.session.scalars(
            select(AuditLog)
            .where(*conditions)
            .order_by(AuditLog.id.desc())
            .offset(offset)
            .limit(limit)
        ).all()
        return rows, total

    def audited_types(self) -> list[str]:
        return list(
            self.session.scalars(
                select(AuditLog.entity_type).distinct().order_by(AuditLog.entity_type)
            )
        )

    def exports(self, limit: int) -> Sequence[ExportHistory]:
        return self.session.scalars(
            select(ExportHistory).order_by(ExportHistory.id.desc()).limit(limit)
        ).all()
