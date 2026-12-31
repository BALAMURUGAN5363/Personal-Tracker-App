"""Application settings and reminders."""

from __future__ import annotations

from datetime import date, datetime, time
from typing import Any

from sqlalchemy import JSON, CheckConstraint, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.constants import Frequency
from app.database.base import Base, IntPk, TimestampMixin, enum_type


class AppSetting(TimestampMixin, Base):
    """A key with any JSON value."""

    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(80), primary_key=True)
    value: Mapped[Any] = mapped_column(JSON)


class Reminder(TimestampMixin, Base):
    """An in-app reminder, optionally about one finance or health item."""

    __tablename__ = "reminders"
    __table_args__ = (
        CheckConstraint(
            "(recurring_id IS NOT NULL) + (essential_need_id IS NOT NULL) "
            "+ (habit_id IS NOT NULL) <= 1",
            name="at_most_one_subject",
        ),
    )

    id: Mapped[IntPk]
    title: Mapped[str] = mapped_column(String(120))
    message: Mapped[str | None] = mapped_column(Text)
    due_date: Mapped[date] = mapped_column(index=True)
    due_time: Mapped[time | None]
    frequency: Mapped[Frequency] = mapped_column(
        enum_type(Frequency, "frequency"), default=Frequency.ONCE
    )
    recurring_id: Mapped[int | None] = mapped_column(
        ForeignKey("recurring_transactions.id", ondelete="CASCADE")
    )
    essential_need_id: Mapped[int | None] = mapped_column(
        ForeignKey("essential_needs.id", ondelete="CASCADE")
    )
    habit_id: Mapped[int | None] = mapped_column(ForeignKey("health_habits.id", ondelete="CASCADE"))
    completed_at: Mapped[datetime | None]
    is_active: Mapped[bool] = mapped_column(default=True)
