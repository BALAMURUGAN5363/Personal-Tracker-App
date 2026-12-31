"""Append-only history: data changes and exports."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import JSON, DateTime, Index, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.constants import AuditAction, ExportFormat, ExportStatus
from app.database.base import Base, IntPk, enum_type


class AuditLog(Base):
    """What changed. Has no foreign key, so entries outlive the rows they describe."""

    __tablename__ = "audit_log"
    __table_args__ = (Index(None, "entity_type", "entity_id"),)

    id: Mapped[IntPk]
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), index=True)
    action: Mapped[AuditAction] = mapped_column(enum_type(AuditAction, "action"))
    entity_type: Mapped[str] = mapped_column(String(50))
    entity_id: Mapped[str] = mapped_column(String(80))
    old_values: Mapped[dict[str, Any] | None] = mapped_column(JSON(none_as_null=True))
    new_values: Mapped[dict[str, Any] | None] = mapped_column(JSON(none_as_null=True))


class ExportHistory(Base):
    __tablename__ = "export_history"

    id: Mapped[IntPk]
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), index=True)
    report_type: Mapped[str] = mapped_column(String(50))
    export_format: Mapped[ExportFormat] = mapped_column(enum_type(ExportFormat, "export_format"))
    period_start: Mapped[date | None]
    period_end: Mapped[date | None]
    file_path: Mapped[str] = mapped_column(String(500))
    file_size_bytes: Mapped[int | None]
    status: Mapped[ExportStatus] = mapped_column(enum_type(ExportStatus, "status"))
    error_message: Mapped[str | None] = mapped_column(Text)
