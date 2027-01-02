"""Made-up entries for demo mode. Only ever put in an empty demo database."""

from __future__ import annotations

import random
from datetime import date, time, timedelta

from sqlalchemy.orm import Session, sessionmaker

from app.core.constants import (
    AccountType,
    CategoryType,
    Justification,
    Necessity,
    SystemCategory,
    TransactionType,
)
from app.core.date_utils import add_months
from app.database.session import session_scope
from app.models import HabitLog, HealthHabit
from app.repositories.finance_repository import FinanceRepository
from app.repositories.health_repository import HealthRepository
from app.schemas.finance import OpeningBalance, TransactionInput
from app.schemas.health import HealthEntryInput
from app.services.finance.transaction_service import apply_opening_balances, insert_transaction
from app.services.health.entry_service import insert_entry

_MONTHS = 4
# Day, title, rupees, category, envelope (0 family, 1 personal), on the card, justification.
_MONTHLY = (
    (2, "House rent", 9_000, "Rent & Housing", 0, False, Justification.JUSTIFIED),
    (3, "Mobile recharge", 299, "Mobile & Internet", 0, False, Justification.JUSTIFIED),
    (5, "Supermarket", 3_450, "Groceries", 0, False, Justification.JUSTIFIED),
    (6, "Bike petrol", 550, "Fuel & Transport", 1, False, Justification.JUSTIFIED),
    (8, "Gym", 800, "Gym & Fitness", 1, False, Justification.JUSTIFIED),
    (11, "Lunch with friends", 620, "Dining Out", 1, False, Justification.NEEDS_REVIEW),
    (13, "Headphones", 1_899, "Shopping", None, True, Justification.UNWANTED),
    (16, "Vegetables", 740, "Groceries", 0, False, Justification.JUSTIFIED),
    (19, "Video streaming", 199, "Subscriptions", None, True, Justification.NEEDS_REVIEW),
    (21, "Medicines", 460, "Medical", 0, False, Justification.JUSTIFIED),
    (24, "Snacks", 180, "Dining Out", 1, False, Justification.UNWANTED),
    (26, "Bike petrol", 550, "Fuel & Transport", 1, False, Justification.JUSTIFIED),
)
_WORKOUTS = ("Strength Training", "Cycling", "Yoga", "Running", "Walking")


def add_demo_data(factory: sessionmaker[Session], *, today: date | None = None) -> bool:
    """Fill an empty database with four months of samples. Returns whether it did."""
    today = today or date.today()
    with session_scope(factory) as session:
        finance, health = FinanceRepository(session), HealthRepository(session)
        if finance.entry_span(date.max) is not None or health.first_entry_date() is not None:
            return False
        first = add_months(today.replace(day=1), 1 - _MONTHS)
        _add_finance(session, finance, first, today)
        _add_health(session, first, today)
    return True


def _add_finance(session: Session, repository: FinanceRepository, first: date, today: date) -> None:
    accounts = repository.accounts()
    primary = next(account for account in accounts if account.envelopes)
    card = next(a for a in accounts if a.account_type is AccountType.CREDIT_CARD)
    reserve = next(a for a in accounts if a.account_type is AccountType.BANK and a.id != primary.id)
    categories = {(c.category_type, c.name): c for c in repository.categories()}
    system = {c.system_key: c.id for c in repository.categories() if c.system_key}
    apply_opening_balances(
        session, [OpeningBalance(account_id=reserve.id, amount_minor=12_500_00)], first
    )
    chance = random.Random(7)

    def add(day: date, **entry: object) -> None:
        if day <= today:
            insert_transaction(session, TransactionInput(transaction_date=day, **entry))

    for number in range(_MONTHS):
        month = add_months(first, number)
        for envelope, rupees in zip(primary.envelopes, (20_000, 12_000, 8_000), strict=False):
            add(
                month,
                transaction_type=TransactionType.INCOME,
                title="Salary",
                amount_minor=rupees * 100,
                account_id=primary.id,
                envelope_id=envelope.id,
                category_id=system[SystemCategory.SALARY],
            )
        add(
            month.replace(day=4),
            transaction_type=TransactionType.TRANSFER,
            title="To reserves",
            amount_minor=5_000_00,
            account_id=primary.id,
            envelope_id=primary.envelopes[-1].id,
            to_account_id=reserve.id,
            category_id=system[SystemCategory.ACCOUNT_TRANSFER],
        )
        on_card = 0
        for day, title, rupees, category_name, part, is_card, review in _MONTHLY:
            category = categories[CategoryType.EXPENSE, category_name]
            amount = rupees * 100 + (chance.randrange(-8, 9) * rupees if rupees < 9_000 else 0)
            on_card += amount if is_card else 0
            necessity = category.default_necessity
            add(
                month.replace(day=day),
                transaction_type=(
                    TransactionType.CREDIT_CARD_SPEND if is_card else TransactionType.EXPENSE
                ),
                title=title,
                amount_minor=amount,
                account_id=card.id if is_card else primary.id,
                envelope_id=None if part is None else primary.envelopes[part].id,
                category_id=category.id,
                necessity=(
                    Necessity.NON_ESSENTIAL if necessity is Necessity.UNCLASSIFIED else necessity
                ),
                justification=review,
            )
        add(
            month.replace(day=28),
            transaction_type=TransactionType.CARD_SETTLEMENT,
            title="Credit Card Bill",
            amount_minor=on_card,
            account_id=primary.id,
            envelope_id=primary.envelopes[1].id,
            to_account_id=card.id,
        )


def _add_health(session: Session, first: date, today: date) -> None:
    chance = random.Random(11)
    repository = HealthRepository(session)
    active = {metric.metric_key for metric in repository.metrics(active_only=True)}
    weight = 74.0
    for offset in range((today - first).days):
        if chance.random() < 0.08:
            continue
        weight += chance.uniform(-0.25, 0.2)
        trained = chance.random() < 0.55
        values: dict[str, object] = {
            "weight_kg": round(weight, 1),
            "steps": chance.randrange(4_200, 11_500, 50),
            "water_l": round(chance.uniform(1.4, 3.1), 1),
            "calories_intake": chance.randrange(1_800, 2_500, 10),
            "mood": chance.randint(2, 5),
            "energy_level": chance.randint(2, 5),
            "stress_level": chance.randint(1, 4),
            "screen_time_hrs": round(chance.uniform(2, 7), 1),
        }
        if trained:
            values |= {
                "workout_type": chance.choice(_WORKOUTS),
                "workout_min": chance.randrange(20, 70, 5),
            }
        insert_entry(
            session,
            HealthEntryInput(
                entry_date=first + timedelta(days=offset),
                sleep_start=time(22, chance.randrange(0, 60, 5)),
                wake_time=time(chance.choice((5, 6)), chance.randrange(0, 60, 5)),
                values={key: value for key, value in values.items() if key in active},
            ),
            today,
        )
    walk = HealthHabit(name="Evening walk", start_date=first)
    session.add(walk)
    session.flush()
    session.add_all(
        HabitLog(habit_id=walk.id, log_date=first + timedelta(days=offset))
        for offset in range((today - first).days)
        if chance.random() < 0.7
    )
