"""Preferences, the optional PIN and the change history.

The PIN keeps other people out of the app's window. It does not encrypt the database file.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import re
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from app import labels
from app.core.constants import AuditAction
from app.core.exceptions import PinError, ValidationError
from app.core.money_utils import format_inr
from app.database.session import session_scope
from app.models import AuditLog
from app.repositories.settings_repository import SettingsRepository
from app.schemas.common import validated
from app.schemas.system import AuditChange, AuditPage, AuditRead, Preferences
from app.services.audit import record_audit

logger = logging.getLogger(__name__)
PREFERENCES_KEY = "preferences"
PIN_KEY = "app_pin"
PIN_TRIES_KEY = "app_pin_tries"
# Kept as they are when a backup is restored, so that an old backup cannot change the lock.
LOCK_KEYS = (PIN_KEY, PIN_TRIES_KEY)
_PIN = re.compile(r"[0-9]{4,12}")
_SCRYPT = {"n": 2**14, "r": 8, "p": 1}
FREE_TRIES = 5
_FIRST_WAIT = timedelta(seconds=30)
_LONGEST_WAIT = timedelta(hours=1)
PAGE_SIZE = 100
# Changed in passing, so they would bury the changes that matter.
_NOT_AUDITED = frozenset({"theme", "export_folder"})
_NAME_FIELDS = ("title", "name", "display_name", "entry_date")
_HIDDEN_FIELDS = frozenset({"id", "created_at"})


def _hash(pin: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    return hashlib.scrypt(pin.encode(), salt=salt, n=n, r=r, p=p, maxmem=256 * n * r)


def _now() -> datetime:
    return datetime.now(UTC)


class SettingsService:
    def __init__(self, factory: sessionmaker[Session]) -> None:
        self._factory = factory

    # --- Preferences ------------------------------------------------------------------

    def preferences(self) -> Preferences:
        with self._factory() as session:
            stored = SettingsRepository(session).value(PREFERENCES_KEY)
        try:
            known = {k: v for k, v in (stored or {}).items() if k in Preferences.model_fields}
            return Preferences(**known)
        except (ValueError, AttributeError):
            logger.warning("Stored preferences are not valid, so the defaults are used")
            return Preferences()

    def update(self, **changes: Any) -> Preferences:
        """Change some preferences and keep the rest."""
        old = self.preferences()
        new = validated(Preferences, **{**old.model_dump(), **changes})
        if new != old:
            with session_scope(self._factory) as session:
                SettingsRepository(session).put(PREFERENCES_KEY, new.model_dump())
                if changes.keys() - _NOT_AUDITED:
                    record_audit(
                        session,
                        AuditAction.UPDATE,
                        "app_settings",
                        PREFERENCES_KEY,
                        old.model_dump(),
                        new.model_dump(),
                    )
        return new

    # --- PIN --------------------------------------------------------------------------

    @property
    def has_pin(self) -> bool:
        with self._factory() as session:
            return SettingsRepository(session).value(PIN_KEY) is not None

    def set_pin(self, pin: str, *, current: str | None = None) -> None:
        """Set a PIN of 4 to 12 digits. Changing one needs the current PIN."""
        if not _PIN.fullmatch(pin):
            raise ValidationError("The PIN must be 4 to 12 digits", field="pin")
        had_one = self.has_pin
        if had_one:
            self.check_pin(current or "")
        salt = secrets.token_bytes(16)
        stored = {
            "method": "scrypt",
            **_SCRYPT,
            "salt": salt.hex(),
            "hash": _hash(pin, salt, **_SCRYPT).hex(),
        }
        with session_scope(self._factory) as session:
            SettingsRepository(session).put(PIN_KEY, stored)
            action = AuditAction.UPDATE if had_one else AuditAction.CREATE
            record_audit(session, action, "app_settings", PIN_KEY, None, None)

    def remove_pin(self, current: str) -> None:
        self.check_pin(current)
        self.reset_pin()

    def reset_pin(self) -> None:
        """Remove the PIN without asking for it, for ``--reset-pin``."""
        with session_scope(self._factory) as session:
            repository = SettingsRepository(session)
            if repository.value(PIN_KEY) is not None:
                record_audit(session, AuditAction.DELETE, "app_settings", PIN_KEY, None, None)
            for key in LOCK_KEYS:
                repository.remove(key)

    def check_pin(self, pin: str, *, now: datetime | None = None) -> None:
        """Raise ``PinError`` unless ``pin`` is right. Does nothing if none is set.

        After 5 wrong tries each further one has to wait, longer every time. The count is
        stored, so restarting the app does not clear it.
        """
        now = now or _now()
        with session_scope(self._factory) as session:
            repository = SettingsRepository(session)
            stored = repository.value(PIN_KEY)
            if stored is None:
                return
            tries = repository.value(PIN_TRIES_KEY) or {"wrong": 0, "until": None}
            until = datetime.fromisoformat(tries["until"]) if tries["until"] else None
            # A wait longer than the longest means that the clock was changed.
            if until is not None and now < until <= now + _LONGEST_WAIT:
                raise PinError(f"Too many wrong tries. Try again in {_wait_text(until - now)}")
            found = _hash(pin, bytes.fromhex(stored["salt"]), stored["n"], stored["r"], stored["p"])
            if hmac.compare_digest(found, bytes.fromhex(stored["hash"])):
                repository.remove(PIN_TRIES_KEY)
                return
            wrong = tries["wrong"] + 1
            wait = None
            if wrong >= FREE_TRIES:
                wait = min(_FIRST_WAIT * 2 ** min(wrong - FREE_TRIES, 10), _LONGEST_WAIT)
            repository.put(
                PIN_TRIES_KEY,
                {"wrong": wrong, "until": (now + wait).isoformat() if wait else None},
            )
        # Raised only now, because an error inside would undo the count.
        if wait:
            raise PinError(f"Wrong PIN. Try again in {_wait_text(wait)}")
        raise PinError("Wrong PIN")

    # --- Change history ---------------------------------------------------------------

    def audited_types(self) -> list[str]:
        with self._factory() as session:
            return SettingsRepository(session).audited_types()

    def audit_log(
        self,
        *,
        entity_type: str | None = None,
        action: AuditAction | None = None,
        offset: int = 0,
        limit: int = PAGE_SIZE,
    ) -> AuditPage:
        """Newest first."""
        with self._factory() as session:
            rows, total = SettingsRepository(session).audit(
                entity_type=entity_type, action=action, offset=offset, limit=limit
            )
            return AuditPage(rows=[_audit_read(row) for row in rows], total_count=total)


def _wait_text(wait: timedelta) -> str:
    seconds = max(1, round(wait.total_seconds()))
    if seconds < 60:
        return f"{seconds} second{'' if seconds == 1 else 's'}"
    minutes = -(-seconds // 60)
    return f"{minutes} minute{'' if minutes == 1 else 's'}"


def local_time(value: datetime) -> datetime:
    """SQLite stores UTC without saying so."""
    return value.replace(tzinfo=UTC).astimezone().replace(tzinfo=None)


def _audit_read(row: AuditLog) -> AuditRead:
    old, new = row.old_values or {}, row.new_values or {}
    latest = new or old
    fields = [name for name in dict.fromkeys([*old, *new]) if name not in _HIDDEN_FIELDS]
    return AuditRead(
        id=row.id,
        created_at=local_time(row.created_at),
        action=row.action,
        entity_type=row.entity_type,
        entity_id=row.entity_id,
        name=next((str(latest[key]) for key in _NAME_FIELDS if latest.get(key)), ""),
        changes=tuple(
            AuditChange(
                field=name, old=_value(name, old.get(name)), new=_value(name, new.get(name))
            )
            for name in fields
            if old.get(name) != new.get(name)
        ),
    )


def _value(field: str, value: Any) -> str:
    if isinstance(value, int) and not isinstance(value, bool):
        if field.endswith("_minor"):
            return format_inr(value)
        if field.endswith("_bp"):
            return labels.format_bp(value)
    return _text(value)


def _text(value: Any) -> str:
    if value is None or value == [] or value == {}:
        return ""
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, dict):
        return ", ".join(f"{key}: {_text(item)}" for key, item in value.items())
    if isinstance(value, list):
        return ", ".join(_text(item) for item in value)
    return str(value)
