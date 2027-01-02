"""DTOs for settings, backups and the change history."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field

from app.core.constants import AuditAction, BackupKind
from app.schemas.common import Schema

Keep = Annotated[int, Field(ge=0, le=365)]


class Preferences(Schema):
    """Choices kept between launches. At least one automatic backup is always kept."""

    theme: Literal["dark", "light"] = "dark"
    export_folder: str | None = Field(default=None, description="None for the app's own folder.")
    backup_daily: bool = True
    keep_daily: Keep = 7
    keep_weekly: Keep = 4
    keep_monthly: Keep = 12


class BackupRead(Schema):
    path: Path
    kind: BackupKind
    created_at: datetime = Field(description="In local time.")
    size_bytes: int


class RestoreResult(Schema):
    restored: Path
    safety_backup: Path


class AuditChange(Schema):
    field: str
    old: str
    new: str


class AuditRead(Schema):
    id: int
    created_at: datetime = Field(description="In local time.")
    action: AuditAction
    entity_type: str
    entity_id: str
    name: str = Field(description="What the record was called, if it had a name.")
    changes: tuple[AuditChange, ...]


class AuditPage(Schema):
    rows: list[AuditRead]
    total_count: int
