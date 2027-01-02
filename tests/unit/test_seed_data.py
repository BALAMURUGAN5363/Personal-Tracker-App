from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.core.validators import require_full_allocation
from app.database.base import Base
from app.database.engine import MIGRATIONS_DIR, create_sqlite_engine, run_migrations
from app.database.seed_data import SEED_VERSION_KEY, seed_defaults
from app.database.session import create_session_factory, session_scope
from app.models import (
    Account,
    AllocationProfile,
    AppSetting,
    Envelope,
    FinanceCategory,
    HealthMetric,
)


def _row_counts(session: Session) -> dict[str, int]:
    return {
        table.name: session.scalar(select(func.count()).select_from(table)) or 0
        for table in Base.metadata.sorted_tables
    }


def _forget_seeding(session: Session) -> None:
    session.delete(session.get_one(AppSetting, SEED_VERSION_KEY))
    session.flush()


def test_accounts_and_envelopes(factory: sessionmaker[Session]) -> None:
    with factory() as session:
        accounts = session.scalars(select(Account).order_by(Account.sort_order)).all()
        assert [account.name for account in accounts] == [
            "ICICI Bank",
            "SBI Bank",
            "Canara Bank",
            "Credit Card",
            "Cash",
        ]
        assert [account.name for account in accounts if account.include_in_total] == [
            "ICICI Bank",
            "SBI Bank",
            "Canara Bank",
        ]
        assert [(e.name, e.bucket) for e in accounts[0].envelopes] == [
            ("Family Expenses", "needs"),
            ("Personal Expenses", "wants"),
            ("Savings", "savings"),
        ]
        assert session.scalar(select(func.count(Envelope.id))) == 3


def test_default_allocation_is_50_30_20(factory: sessionmaker[Session]) -> None:
    with factory() as session:
        profile = session.scalars(select(AllocationProfile).filter_by(is_active=True)).one()
        percentages = [rule.percent_bp for rule in profile.rules]
        assert percentages == [5_000, 3_000, 2_000]
        require_full_allocation(percentages)


def test_health_metrics(factory: sessionmaker[Session]) -> None:
    with factory() as session:
        metrics = session.scalars(select(HealthMetric).order_by(HealthMetric.sort_order)).all()
        assert [metric.display_name for metric in metrics] == [
            "Weight (kg)",
            "Sleep (hrs)",
            "Steps",
            "Water (L)",
            "Workout Type",
            "Workout (min)",
            "Calories Intake",
            "Mood (1-5)",
            "Sleep Quality",
            "Energy Level",
            "Stress Level",
            "Screen Time",
            "Meal Regularity",
        ]
        by_key = {metric.metric_key: metric for metric in metrics}
        assert by_key["steps"].default_target == 8_000
        assert (by_key["mood"].min_value, by_key["mood"].max_value) == (1, 5)
        assert "Strength Training" in (by_key["workout_type"].options or [])


def test_seeding_again_adds_nothing(factory: sessionmaker[Session]) -> None:
    with session_scope(factory) as session:
        before = _row_counts(session)
        assert seed_defaults(session) == 0
        assert _row_counts(session) == before


def test_seeding_without_the_marker_adds_no_duplicates(factory: sessionmaker[Session]) -> None:
    with session_scope(factory) as session:
        before = _row_counts(session)
        _forget_seeding(session)
        assert seed_defaults(session) == 0
        assert _row_counts(session) == before


def test_missing_rows_are_filled_in_without_overwriting(factory: sessionmaker[Session]) -> None:
    with session_scope(factory) as session:
        session.delete(session.scalars(select(FinanceCategory).filter_by(name="Travel")).one())
        cash = session.scalars(select(Account).filter_by(name="Cash")).one()
        cash.opening_balance_minor = 50_000
        _forget_seeding(session)
        assert seed_defaults(session) == 1
        assert cash.opening_balance_minor == 50_000


def test_user_renames_and_deletions_survive_a_relaunch(factory: sessionmaker[Session]) -> None:
    with session_scope(factory) as session:
        session.scalars(select(Account).filter_by(name="SBI Bank")).one().name = "SBI Joint"
        session.delete(session.scalars(select(Account).filter_by(name="Cash")).one())
    with session_scope(factory) as session:
        assert seed_defaults(session) == 0
        names = set(session.scalars(select(Account.name)))
        assert names == {"ICICI Bank", "SBI Joint", "Canara Bank", "Credit Card"}


def test_a_phase_1_database_gains_keys_and_only_the_new_category(tmp_path: Path) -> None:
    engine = create_sqlite_engine(tmp_path / "old.db")
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS_DIR))
    with engine.connect() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "fa5532201082")
    insert = text(
        "INSERT INTO finance_categories (id, name, category_type, default_necessity, "
        "is_system, is_active, sort_order) VALUES (:id, :name, :kind, 'unclassified', 1, 1, 0)"
    )
    with engine.begin() as connection:
        # A user who kept only two categories.
        connection.execute(insert, {"id": 1, "name": "Salary", "kind": "income"})
        connection.execute(insert, {"id": 2, "name": "My own", "kind": "expense"})
        connection.execute(text("INSERT INTO app_settings (key, value) VALUES ('seed_version', 1)"))

    run_migrations(engine)
    factory = create_session_factory(engine)
    with session_scope(factory) as session:
        assert seed_defaults(session) == 2
        assert seed_defaults(session) == 0
    with factory() as session:
        found = session.execute(select(FinanceCategory.name, FinanceCategory.system_key)).all()
        assert {tuple(row) for row in found} == {
            ("Allowance", "allowance_received"),
            ("My own", None),
            ("Salary", "salary"),
        }
        assert session.scalars(select(HealthMetric.metric_key)).all() == ["meal_regularity"]
    engine.dispose()


def test_a_version_2_database_gains_only_meal_regularity(factory: sessionmaker[Session]) -> None:
    with session_scope(factory) as session:
        for model, name in ((HealthMetric, "Meal Regularity"), (HealthMetric, "Screen Time")):
            session.delete(session.scalars(select(model).filter_by(display_name=name)).one())
        session.delete(session.scalars(select(FinanceCategory).filter_by(name="Allowance")).first())
        session.get_one(AppSetting, SEED_VERSION_KEY).value = 2
        session.flush()
        assert seed_defaults(session) == 1
        assert session.scalars(select(HealthMetric).filter_by(metric_key="meal_regularity")).one()
