from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from app.core.constants import FinancialGoalType, GoalStatus
from app.core.exceptions import ConfirmationRequiredError, NotFoundError, ValidationError
from app.schemas.common import validated
from app.schemas.planning import GoalInput, GoalRead
from app.services.finance import FinanceServices
from tests.ledger import MARCH, Ledger

TODAY = date(2026, 3, 15)


def _goal(finance: FinanceServices, target: int = 1_000_000, **extra: object) -> int:
    values = {"name": "Mixer", "start_date": date(2026, 1, 1)} | extra
    return finance.savings.create(validated(GoalInput, target_amount_minor=target, **values))


def _read(finance: FinanceServices, goal_id: int, today: date = TODAY) -> GoalRead:
    return finance.savings.goal(goal_id, today=today)


def test_progress_and_required_contribution(finance: FinanceServices) -> None:
    goal_id = _goal(finance, initial_amount_minor=250_000, target_date=date(2026, 6, 30))
    finance.savings.contribute(goal_id, 50_000, date(2026, 2, 1))
    goal = _read(finance, goal_id)
    assert (goal.saved_minor, goal.remaining_minor) == (300_000, 700_000)
    assert goal.progress_percent == Decimal("30.0")
    assert goal.required_monthly_minor == 175_000  # March, April, May and June.
    finance.savings.contribute(goal_id, 100_000, date(2026, 3, 1))
    assert _read(finance, goal_id).required_monthly_minor == 200_000  # Three months left.


def test_required_contribution_rounds_up(finance: FinanceServices) -> None:
    goal_id = _goal(finance, 100, target_date=date(2026, 5, 1))
    assert _read(finance, goal_id).required_monthly_minor == 34


def test_without_a_date_nothing_is_required(finance: FinanceServices) -> None:
    goal = _read(finance, _goal(finance))
    assert goal.required_monthly_minor is goal.payments_left is goal.is_on_track is None


def test_past_its_date_the_rest_is_needed_now(finance: FinanceServices) -> None:
    goal = _read(finance, _goal(finance, target_date=date(2026, 2, 1)))
    assert goal.is_late and goal.required_monthly_minor == 1_000_000


@pytest.mark.parametrize(("planned", "on_track"), [(250_000, True), (249_999, False)])
def test_on_track(finance: FinanceServices, planned: int, on_track: bool) -> None:
    goal_id = _goal(finance, target_date=date(2026, 6, 1), monthly_contribution_minor=planned)
    assert _read(finance, goal_id).is_on_track is on_track


def test_more_than_the_target(finance: FinanceServices) -> None:
    goal_id = _goal(finance, 1_000, target_date=date(2026, 2, 1))
    finance.savings.contribute(goal_id, 1_500, TODAY)
    goal = _read(finance, goal_id)
    assert goal.is_complete and not goal.is_late
    assert (goal.remaining_minor, goal.required_monthly_minor) == (0, 0)
    assert goal.progress_percent == Decimal("150.0")


def test_installments(finance: FinanceServices, ledger: Ledger) -> None:
    goal_id = _goal(
        finance,
        900_000,
        goal_type=FinancialGoalType.INSTALLMENT,
        monthly_contribution_minor=200_000,
    )
    goal = _read(finance, goal_id)
    assert (goal.payments_left, goal.finishes_in) == (5, date(2026, 7, 1))
    paid = finance.savings.pay(
        goal_id, amount_minor=200_000, paid_on=TODAY, account_id=ledger.canara
    )
    goal = _read(finance, goal_id)
    assert (goal.saved_minor, goal.payments_left) == (200_000, 4)
    assert goal.finishes_in == date(2026, 7, 1)
    assert finance.cashflow.summary(MARCH).expenditure_minor == 200_000

    # The goal follows its transaction through edits, deletion and undo.
    entry = finance.expenses.prepare(
        account_id=ledger.canara, amount_minor=150_000, spent_on=date(2026, 3, 2), title="Course"
    )
    finance.transactions.update(paid.id, entry)
    (contribution,) = _read(finance, goal_id).contributions
    assert contribution.amount_minor == 150_000
    assert contribution.contribution_date == date(2026, 3, 2)
    finance.transactions.delete([paid.id], confirmed=True)
    assert _read(finance, goal_id).saved_minor == 0
    finance.transactions.undo()
    assert _read(finance, goal_id).saved_minor == 150_000
    finance.transactions.undo()
    assert _read(finance, goal_id).saved_minor == 200_000
    finance.transactions.undo()
    assert _read(finance, goal_id).contributions == []


def test_a_transfer_can_count_towards_a_goal(finance: FinanceServices, ledger: Ledger) -> None:
    goal_id = _goal(finance)
    moved = ledger.move(60_000, ledger.icici, ledger.canara)
    finance.savings.link(goal_id, moved.id)
    assert _read(finance, goal_id).saved_minor == 60_000
    assert finance.transactions.payment_candidates("goal_id", MARCH) == []
    (contribution,) = _read(finance, goal_id).contributions
    finance.savings.remove_contribution(contribution.id)
    assert _read(finance, goal_id).saved_minor == 0
    assert finance.transactions.get(moved.id).amount_minor == 60_000


def test_withdrawals_cannot_go_below_zero(finance: FinanceServices) -> None:
    goal_id = _goal(finance, initial_amount_minor=1_000)
    finance.savings.contribute(goal_id, 500, TODAY)
    finance.savings.withdraw(goal_id, 1_200, TODAY)
    assert _read(finance, goal_id).saved_minor == 300
    with pytest.raises(ValidationError, match="only holds ₹ 3.00"):
        finance.savings.withdraw(goal_id, 301, TODAY)
    added = next(c for c in _read(finance, goal_id).contributions if c.amount_minor > 0)
    with pytest.raises(ValidationError, match="withdrawal first"):
        finance.savings.remove_contribution(added.id)
    with pytest.raises(ValidationError):
        finance.savings.contribute(goal_id, 0, TODAY)


@pytest.mark.parametrize("bad", [{"target": 0}, {"target_date": date(2025, 12, 31)}, {"name": ""}])
def test_bad_goals_are_refused(finance: FinanceServices, bad: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        _goal(finance, **bad)  # type: ignore[arg-type]


def test_goal_life_cycle(finance: FinanceServices) -> None:
    later, sooner = _goal(finance, target_date=date(2027, 1, 1)), None
    sooner = _goal(finance, name="Sooner", target_date=date(2026, 9, 1))
    undated = _goal(finance, name="Undated")
    assert [g.id for g in finance.savings.goals()] == [sooner, later, undated]
    finance.savings.set_status(later, GoalStatus.PAUSED)
    assert _read(finance, later).status is GoalStatus.PAUSED
    with pytest.raises(ConfirmationRequiredError):
        finance.savings.delete(later)
    finance.savings.delete(later, confirmed=True)
    with pytest.raises(NotFoundError):
        _read(finance, later)


def test_removing_a_noted_amount_has_to_be_confirmed(
    finance: FinanceServices, ledger: Ledger
) -> None:
    goal_id = _goal(finance)
    finance.savings.contribute(goal_id, 500, TODAY)
    (noted,) = _read(finance, goal_id).contributions
    with pytest.raises(ConfirmationRequiredError, match="₹ 5.00.*cannot be undone"):
        finance.savings.remove_contribution(noted.id)
    assert _read(finance, goal_id).saved_minor == 500
    finance.savings.remove_contribution(noted.id, confirmed=True)
    assert _read(finance, goal_id).contributions == []
