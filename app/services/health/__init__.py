"""Health services, wired together for the UI."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.orm import Session, sessionmaker

from app.services.health.analytics_service import HealthAnalyticsService
from app.services.health.entry_service import HealthEntryService
from app.services.health.goal_service import HealthGoalService
from app.services.health.habit_service import HabitService
from app.services.health.metric_service import MetricService


@dataclass(frozen=True, slots=True)
class HealthServices:
    metrics: MetricService
    entries: HealthEntryService
    analytics: HealthAnalyticsService
    habits: HabitService
    goals: HealthGoalService


def create_health_services(factory: sessionmaker[Session]) -> HealthServices:
    return HealthServices(
        metrics=MetricService(factory),
        entries=HealthEntryService(factory),
        analytics=HealthAnalyticsService(factory),
        habits=HabitService(factory),
        goals=HealthGoalService(factory),
    )
