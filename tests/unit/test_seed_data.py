from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.validators import require_full_allocation
from app.database.base import Base
from app.database.seed_data import SEED_VERSION_KEY, seed_defaults
from app.database.session import session_scope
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
