"""Application exception hierarchy."""

from __future__ import annotations


class PersonalPulseError(Exception):
    """Base class for every error raised on purpose by the application."""


class ValidationError(PersonalPulseError, ValueError):
    """User or caller input is not acceptable."""

    def __init__(self, message: str, *, field: str | None = None) -> None:
        super().__init__(message)
        self.field = field


class MoneyError(ValidationError):
    """A value cannot be represented exactly as paise."""


class DateRangeError(ValidationError):
    """A date range or preset is incomplete or inverted."""


class NotFoundError(PersonalPulseError):
    """The record does not exist, or no longer does."""


class ConfirmationRequiredError(PersonalPulseError):
    """The action removes data and was not confirmed. The message is the question to ask."""


class UndoError(PersonalPulseError):
    """There is nothing to undo, or the records have changed since."""


class DatabaseError(PersonalPulseError):
    """The database could not be opened, migrated or seeded."""
