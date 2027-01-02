"""Settings, backups, imports and reports, wired together for the UI."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import Engine

from app.config import AppConfig
from app.database.session import create_session_factory
from app.services.finance import FinanceServices
from app.services.health import HealthServices
from app.services.reports import ReportService
from app.services.system.backup_service import BackupService
from app.services.system.import_service import ImportService
from app.services.system.settings_service import SettingsService


@dataclass(frozen=True, slots=True)
class SystemServices:
    config: AppConfig
    settings: SettingsService
    backups: BackupService
    imports: ImportService
    reports: ReportService


def create_system_services(
    config: AppConfig, engine: Engine, finance: FinanceServices, health: HealthServices
) -> SystemServices:
    factory = create_session_factory(engine)
    return SystemServices(
        config=config,
        settings=SettingsService(factory),
        backups=BackupService(config, engine),
        imports=ImportService(factory),
        reports=ReportService(factory, finance, health),
    )
