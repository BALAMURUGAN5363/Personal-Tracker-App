from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import Engine, func, inspect, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.config import AppConfig, load_config
from app.core.constants import (
    AccountType,
    Justification,
    Necessity,
    TransactionStatus,
    TransactionType,
)
from app.core.exceptions import DatabaseError
from app.database import engine as engine_module
from app.database.base import Base
from app.database.engine import initialize_database
from app.database.session import session_scope
from app.models import Account, AllocationProfile, Envelope, FinanceTransaction

# Section 4 of the specification.
EXPECTED_TABLES = {
    "accounts",
    "allocation_profiles",
    "allocation_rules",
    "app_settings",
    "audit_log",
    "envelopes",
    "essential_needs",
    "export_history",
    "finance_categories",
    "finance_transactions",
    "financial_goals",
    "goal_contributions",
    "habit_logs",
    "health_activities",
    "health_entries",
    "health_goal_history",
    "health_goals",
    "health_habits",
    "health_metric_values",
    "health_metrics",
    "monthly_budgets",
    "recurring_transactions",
    "reminders",
    "transaction_tag_map",
    "transaction_tags",
}


def _account_id(session: Session, name: str) -> int:
    return session.scalars(select(Account.id).filter_by(name=name)).one()


def _transaction(session: Session, **overrides: object) -> FinanceTransaction:
    values: dict[str, object] = {
        "transaction_date": date(2026, 3, 18),
        "transaction_type": TransactionType.EXPENSE,
        "amount_minor": 29_950,
        "title": "Test",
        "account_id": _account_id(session, "ICICI Bank"),
    }
    return FinanceTransaction(**(values | overrides))


def test_creates_every_table(engine: Engine) -> None:
    assert set(inspect(engine).get_table_names()) == EXPECTED_TABLES | {"alembic_version"}


def test_migrations_match_the_models(engine: Engine) -> None:
    with engine.connect() as connection:
        context = MigrationContext.configure(connection, opts={"compare_type": True})
        assert compare_metadata(context, Base.metadata) == []


def test_second_launch_keeps_data(config: AppConfig, factory: sessionmaker[Session]) -> None:
    with session_scope(factory) as session:
        session.add(Account(name="Extra", account_type=AccountType.BANK))
    second = initialize_database(config)
    with Session(second) as session:
        assert _account_id(session, "Extra")
    second.dispose()


def test_data_dir_may_contain_percent_and_spaces(tmp_path: Path) -> None:
    initialize_database(load_config(tmp_path / "50% off folder")).dispose()


def test_failed_migration_leaves_nothing_behind(
    config: AppConfig, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    migrations = tmp_path / "migrations"
    (migrations / "versions").mkdir(parents=True)
    env = (engine_module.MIGRATIONS_DIR / "env.py").read_text(encoding="utf-8")
    (migrations / "env.py").write_text(env, encoding="utf-8")
    (migrations / "versions" / "broken.py").write_text(
        "from alembic import op\n"
        "revision, down_revision = 'broken', None\n"
        "def upgrade():\n"
        "    op.execute('CREATE TABLE half_done (id INTEGER)')\n"
        "    op.execute('INSERT INTO missing VALUES (1)')\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(engine_module, "MIGRATIONS_DIR", migrations)
    with pytest.raises(DatabaseError):
        initialize_database(config)
    left_over = engine_module.create_sqlite_engine(config.database_path)
    assert inspect(left_over).get_table_names() == []
    left_over.dispose()


def test_corrupt_file_is_reported(config: AppConfig) -> None:
    config.ensure_directories()
    config.database_path.write_bytes(b"this is not a database" * 100)
    with pytest.raises(DatabaseError):
        initialize_database(config)


def test_session_scope_rolls_back(factory: sessionmaker[Session]) -> None:
    with pytest.raises(RuntimeError), session_scope(factory) as session:
        session.add(Account(name="Ghost", account_type=AccountType.BANK))
        session.flush()
        raise RuntimeError
    with factory() as session:
        assert session.scalar(select(func.count()).where(Account.name == "Ghost")) == 0


def test_foreign_keys_are_enforced_after_migrating(factory: sessionmaker[Session]) -> None:
    with factory() as session:
        assert session.scalar(text("PRAGMA foreign_keys")) == 1
        session.add(Envelope(account_id=9_999, name="Orphan", bucket="needs"))
        with pytest.raises(IntegrityError):
            session.flush()


def test_transaction_defaults(factory: sessionmaker[Session]) -> None:
    with session_scope(factory) as session:
        session.add(_transaction(session))
    with factory() as session:
        saved = session.scalars(select(FinanceTransaction)).one()
        assert saved.amount_minor == 29_950
        assert saved.necessity is Necessity.UNCLASSIFIED
        assert saved.justification is Justification.NEEDS_REVIEW
        assert saved.created_at is not None


def test_valid_movements_are_accepted(factory: sessionmaker[Session]) -> None:
    with session_scope(factory) as session:
        icici = _account_id(session, "ICICI Bank")
        family, personal = session.scalars(select(Envelope.id).order_by(Envelope.sort_order)).all()[
            :2
        ]
        session.add_all(
            [
                _transaction(
                    session,
                    transaction_type=TransactionType.TRANSFER,
                    to_account_id=icici,
                    envelope_id=family,
                    to_envelope_id=personal,
                ),
                _transaction(
                    session,
                    transaction_type=TransactionType.CARD_SETTLEMENT,
                    to_account_id=_account_id(session, "Credit Card"),
                ),
                _transaction(session, amount_minor=0, status=TransactionStatus.SKIPPED),
            ]
        )


@pytest.mark.parametrize(
    "overrides",
    [
        {"amount_minor": 0},
        {"amount_minor": -1},
        {"transaction_type": TransactionType.TRANSFER},
        {"to_account_id": 2},
        {"transaction_type": TransactionType.TRANSFER, "to_account_id": 1},
        {"to_envelope_id": 1},
    ],
    ids=[
        "zero amount",
        "negative amount",
        "transfer without destination",
        "expense with destination",
        "transfer to itself",
        "destination envelope without account",
    ],
)
def test_invalid_transactions_are_refused(
    factory: sessionmaker[Session], overrides: dict[str, object]
) -> None:
    with factory() as session:
        assert _account_id(session, "ICICI Bank") == 1
        session.add(_transaction(session, **overrides))
        with pytest.raises(IntegrityError, match="CHECK"):
            session.flush()


def test_only_one_active_allocation_profile(factory: sessionmaker[Session]) -> None:
    with factory() as session:
        session.add(AllocationProfile(name="Second", is_active=True))
        with pytest.raises(IntegrityError, match="UNIQUE"):
            session.flush()
