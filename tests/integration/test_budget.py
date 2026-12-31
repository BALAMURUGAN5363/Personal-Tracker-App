from __future__ import annotations

from collections.abc import Callable
from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.constants import BudgetBucket, BudgetStatus
from app.core.exceptions import ConfirmationRequiredError, ValidationError
from app.models import MonthlyBudget
from app.schemas.common import validated
from app.schemas.planning import MonthBudget, ProfileInput, SliceInput
from app.services.finance import FinanceServices
from app.services.finance.budget_service import budget_status
from tests.ledger import APRIL, MARCH, Ledger

IN_MARCH, IN_APRIL = date(2026, 3, 20), date(2026, 4, 20)
NEEDS, WANTS, SAVINGS = BudgetBucket.NEEDS, BudgetBucket.WANTS, BudgetBucket.SAVINGS


def _split(name: str, *percents: int) -> ProfileInput:
    buckets = (NEEDS, WANTS, SAVINGS)
    return validated(
        ProfileInput,
        name=name,
        slices=tuple(
            SliceInput(name=bucket.value.title(), percent_bp=percent * 100, bucket=bucket)
            for bucket, percent in zip(buckets, percents, strict=True)
        ),
    )


def _active_id(finance: FinanceServices) -> int:
    return next(p.id for p in finance.budget.profiles() if p.is_active)


def _allocated(budget: MonthBudget) -> list[int]:
    return [line.allocated_minor for line in budget.lines]


def _stored(factory: sessionmaker[Session]) -> list[tuple[object, ...]]:
    with factory() as session:
        return [
            tuple(getattr(row, column.key) for column in MonthlyBudget.__table__.columns)
            for row in session.scalars(select(MonthlyBudget).order_by(MonthlyBudget.id))
        ]


# --- Profiles must add up -------------------------------------------------------------


@pytest.mark.parametrize("percents", [(50, 30, 19), (50, 30, 21), (0, 0, 0), (100, 100, 100)])
def test_totals_other_than_100_percent_are_refused(percents: tuple[int, ...]) -> None:
    with pytest.raises(ValidationError, match="must total 100%"):
        _split("Bad", *percents)


def test_a_hundredth_of_a_percent_matters() -> None:
    parts = [SliceInput(name="A", percent_bp=9_999)]
    with pytest.raises(ValidationError, match="not 99.99%"):
        validated(ProfileInput, name="Bad", slices=parts)
    parts.append(SliceInput(name="B", percent_bp=1))
    assert len(validated(ProfileInput, name="Good", slices=parts).slices) == 2


@pytest.mark.parametrize(
    ("first", "second", "message"),
    [
        ({"name": "A"}, {"name": "a"}, "different name"),
        ({"name": "A", "bucket": NEEDS}, {"name": "B", "bucket": NEEDS}, "same envelope"),
        ({"name": "A", "category_ids": (1,)}, {"name": "B", "category_ids": (1, 2)}, "one slice"),
        ({"name": "A", "category_ids": (1,)}, {"name": "B", "bucket": WANTS}, "not both"),
    ],
)
def test_overlapping_slices_are_refused(
    first: dict[str, object], second: dict[str, object], message: str
) -> None:
    slices = [SliceInput(percent_bp=5_000, **part) for part in (first, second)]  # type: ignore[arg-type]
    with pytest.raises(ValidationError, match=message):
        validated(ProfileInput, name="Bad", slices=slices)


def test_a_refused_profile_changes_nothing(finance: FinanceServices, ledger: Ledger) -> None:
    before = finance.budget.profiles()
    income = SliceInput(name="A", percent_bp=10_000, category_ids=(99_999,))
    with pytest.raises(ValidationError, match="expense categories"):
        finance.budget.update_profile(before[0].id, ProfileInput(name="X", slices=(income,)))
    assert finance.budget.profiles() == before


def test_profile_life_cycle(finance: FinanceServices) -> None:
    default = _active_id(finance)
    template = finance.budget.template("Seven ways")
    assert [part.name for part in template.slices] == [
        "Essentials",
        "Savings",
        "Emergency",
        "Family",
        "Learning",
        "Lifestyle",
        "Other",
    ]
    mine = finance.budget.create_profile(template)
    with pytest.raises(ValidationError, match="already a profile"):
        finance.budget.create_profile(_split("seven WAYS", 50, 30, 20))
    finance.budget.activate(mine)
    assert _active_id(finance) == mine
    with pytest.raises(ValidationError, match="Switch to another"):
        finance.budget.delete_profile(mine)
    with pytest.raises(ValidationError, match="built in"):
        finance.budget.delete_profile(default)
    finance.budget.activate(default)
    with pytest.raises(ConfirmationRequiredError):
        finance.budget.delete_profile(mine)
    finance.budget.delete_profile(mine, confirmed=True)
    assert [p.id for p in finance.budget.profiles()] == [default]


# --- Snapshots ------------------------------------------------------------------------


@pytest.mark.parametrize("action", ["edit", "switch", "delete"])
def test_changing_profiles_never_alters_a_past_month(
    finance: FinanceServices, ledger: Ledger, factory: sessionmaker[Session], action: str
) -> None:
    ledger.receive(1_000_000)
    ledger.spend(300_000, envelope_id=ledger.family)
    ledger.receive(1_000_000, on=APRIL.start)
    before = finance.budget.month(MARCH.start, today=IN_APRIL)
    assert before.is_closed and _allocated(before) == [500_000, 300_000, 200_000]
    rows = _stored(factory)

    default = _active_id(finance)
    if action == "edit":
        finance.budget.update_profile(default, _split("50/30/20", 10, 10, 80), today=IN_APRIL)
    else:
        new = finance.budget.create_profile(_split("New", 10, 10, 80))
        finance.budget.activate(new, today=IN_APRIL)
        if action == "delete":
            finance.budget.activate(default, today=IN_APRIL)
            finance.budget.delete_profile(new, confirmed=True)

    assert finance.budget.month(MARCH.start, today=IN_APRIL) == before
    assert _stored(factory) == rows
    now = finance.budget.month(APRIL.start, today=IN_APRIL)
    expected = [500_000, 300_000, 200_000] if action == "delete" else [100_000, 100_000, 800_000]
    assert not now.is_closed and _allocated(now) == expected


def test_a_past_month_nobody_opened_is_closed_before_the_rules_change(
    finance: FinanceServices, ledger: Ledger, factory: sessionmaker[Session]
) -> None:
    ledger.receive(1_000_000)
    assert _stored(factory) == []
    finance.budget.update_profile(
        _active_id(finance), _split("50/30/20", 10, 10, 80), today=IN_APRIL
    )
    march = finance.budget.month(MARCH.start, today=IN_APRIL)
    assert _allocated(march) == [500_000, 300_000, 200_000]


def test_the_current_month_follows_the_active_profile(
    finance: FinanceServices, ledger: Ledger, factory: sessionmaker[Session]
) -> None:
    ledger.receive(1_000_000)
    assert not finance.budget.month(MARCH.start, today=IN_MARCH).is_closed
    finance.budget.update_profile(
        _active_id(finance), _split("50/30/20", 60, 20, 20), today=IN_MARCH
    )
    march = finance.budget.month(MARCH.start, today=IN_MARCH)
    assert _allocated(march) == [600_000, 200_000, 200_000]
    assert _stored(factory) == []


def test_deleting_the_source_profile_keeps_the_snapshot(
    finance: FinanceServices, ledger: Ledger
) -> None:
    ledger.receive(1_000_000)
    default = _active_id(finance)
    mine = finance.budget.create_profile(_split("Mine", 60, 20, 20))
    finance.budget.activate(mine, today=IN_MARCH)
    finance.budget.activate(default, today=IN_APRIL)
    finance.budget.delete_profile(mine, confirmed=True)
    march = finance.budget.month(MARCH.start, today=IN_APRIL)
    assert march.profile_name is None
    assert _allocated(march) == [600_000, 200_000, 200_000]


def test_late_income_is_used_only_when_asked(finance: FinanceServices, ledger: Ledger) -> None:
    ledger.receive(1_000_000)
    finance.budget.close_past_months(today=IN_APRIL)
    finance.budget.update_profile(
        _active_id(finance), _split("50/30/20", 10, 10, 80), today=IN_APRIL
    )
    ledger.receive(500_001)
    march = finance.budget.month(MARCH.start, today=IN_APRIL)
    assert (march.income_minor, march.recorded_income_minor) == (1_000_000, 1_500_001)
    assert _allocated(march) == [500_000, 300_000, 200_000]
    finance.budget.use_recorded_income(MARCH.start)
    march = finance.budget.month(MARCH.start, today=IN_APRIL)
    assert sum(_allocated(march)) == march.income_minor == 1_500_001
    assert [line.percent_bp for line in march.lines] == [5_000, 3_000, 2_000]


def test_empty_months_are_not_closed(finance: FinanceServices, ledger: Ledger) -> None:
    ledger.receive(100, on=date(2026, 1, 5))
    assert finance.budget.close_past_months(today=IN_APRIL) == 1
    assert finance.budget.close_past_months(today=IN_APRIL) == 0


# --- Status ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("spent", "status"),
    [
        (0, BudgetStatus.COMFORTABLE),
        (69_999, BudgetStatus.COMFORTABLE),
        (70_000, BudgetStatus.APPROACHING),
        (89_999, BudgetStatus.APPROACHING),
        (90_000, BudgetStatus.NEAR_LIMIT),
        (100_000, BudgetStatus.NEAR_LIMIT),
        (100_001, BudgetStatus.OVERSPENT),
    ],
)
def test_status_thresholds(spent: int, status: BudgetStatus) -> None:
    assert budget_status(spent, 100_000) is status


def test_status_of_an_empty_budget() -> None:
    assert budget_status(1, 0) is BudgetStatus.OVERSPENT
    assert budget_status(0, 0) is BudgetStatus.COMFORTABLE


def test_no_income_means_no_status_and_no_percentages(
    finance: FinanceServices, ledger: Ledger
) -> None:
    ledger.spend(5_000, envelope_id=ledger.family)
    needs = finance.budget.month(MARCH.start, today=IN_MARCH).lines[0]
    assert (needs.actual_minor, needs.status, needs.used_percent) == (5_000, None, None)


def test_custom_profile_follows_categories(finance: FinanceServices, ledger: Ledger) -> None:
    mine = finance.budget.create_profile(finance.budget.template("Mine"))
    finance.budget.activate(mine, today=IN_MARCH)
    ledger.receive(1_000_000)
    ledger.spend(390_000, category_id=ledger.category("Groceries"))
    ledger.spend(60_000, account=ledger.card, category_id=ledger.category("Travel"))
    ledger.spend(7_000)
    month = finance.budget.month(MARCH.start, today=IN_MARCH)
    lines = {line.name: line for line in month.lines}
    assert lines["Essentials"].status is BudgetStatus.NEAR_LIMIT
    assert lines["Essentials"].remaining_minor == 10_000
    assert lines["Lifestyle"].status is BudgetStatus.OVERSPENT
    assert (lines["Savings"].actual_minor, lines["Savings"].status) == (543_000, None)
    assert lines["Emergency"].actual_minor is None
    assert month.untracked_minor == 7_000


# --- 50/30/20 analysis ----------------------------------------------------------------


def test_analysis_matches_the_datasheet(finance: FinanceServices, ledger: Ledger) -> None:
    ledger.receive(1_000_000)
    ledger.spend(400_000, envelope_id=ledger.family)
    ledger.spend(200_000, envelope_id=ledger.personal)
    ledger.receive(1_000_000, on=APRIL.start)
    ledger.spend(900_000, on=APRIL.end, envelope_id=ledger.family)
    ledger.spend(300_000, on=APRIL.end, envelope_id=ledger.personal)
    result = finance.budget.analysis(2026)
    march, april = result.months[2], result.months[3]
    assert march.savings_minor == 400_000
    assert [march.needs_percent, march.wants_percent, march.savings_percent] == [
        Decimal("40.0"),
        Decimal("20.0"),
        Decimal("40.0"),
    ]
    assert (april.savings_minor, april.savings_percent) == (-200_000, Decimal("-20.0"))
    assert (result.total.income_minor, result.total.savings_minor) == (2_000_000, 200_000)
    assert result.total.savings_percent == Decimal("10.0")
    assert result.months[0].needs_percent is None
    assert result.target_bp == {NEEDS: 5_000, WANTS: 3_000, SAVINGS: 2_000}


def test_a_card_bill_counts_once(finance: FinanceServices, ledger: Ledger) -> None:
    ledger.receive(1_000_000)
    ledger.spend(80_000, account=ledger.card)
    ledger.move(80_000, ledger.icici, ledger.card, from_envelope_id=ledger.family)
    march = finance.budget.analysis(2026).months[2]
    assert (march.needs_minor, march.outside_minor, march.savings_minor) == (80_000, 0, 920_000)


def test_transfers_are_neither_needs_nor_wants(finance: FinanceServices, ledger: Ledger) -> None:
    ledger.receive(1_000_000)
    ledger.move(
        5_000,
        ledger.icici,
        ledger.icici,
        from_envelope_id=ledger.family,
        to_envelope_id=ledger.personal,
    )
    ledger.move(6_000, ledger.icici, ledger.canara, from_envelope_id=ledger.savings)
    ledger.spend(3_000, account=ledger.canara)
    march = finance.budget.analysis(2026).months[2]
    assert (march.needs_minor, march.wants_minor, march.outside_minor) == (0, 0, 3_000)


def test_target_uses_the_active_split_when_it_has_all_three(finance: FinanceServices) -> None:
    set_active: Callable[[int], None] = finance.budget.activate
    set_active(finance.budget.create_profile(_split("60/20/20", 60, 20, 20)))
    assert finance.budget.analysis(2026).target_bp[NEEDS] == 6_000
    set_active(finance.budget.create_profile(finance.budget.template("Seven")))
    assert finance.budget.analysis(2026).target_bp[NEEDS] == 5_000
