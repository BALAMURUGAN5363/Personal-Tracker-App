"""Savings goals, planned purchases and instalment plans."""

from __future__ import annotations

from datetime import date

from sqlalchemy.orm import Session, sessionmaker

from app.core.constants import AuditAction, GoalStatus
from app.core.date_utils import add_months
from app.core.exceptions import ConfirmationRequiredError, NotFoundError, ValidationError
from app.core.money_utils import format_inr, percent_of
from app.core.validators import require_amount_minor
from app.database.session import session_scope
from app.models import FinancialGoal, GoalContribution
from app.repositories.commitment_repository import CommitmentRepository
from app.schemas.finance import TransactionLinks, TransactionRead
from app.schemas.planning import ContributionRead, GoalInput, GoalRead
from app.services.audit import column_values, record_audit
from app.services.finance.expense_service import ExpenseService
from app.services.finance.transaction_service import TransactionService

_TABLE = FinancialGoal.__tablename__
_CONTRIBUTIONS = GoalContribution.__tablename__


class SavingsService:
    def __init__(
        self,
        factory: sessionmaker[Session],
        transactions: TransactionService,
        expenses: ExpenseService,
    ) -> None:
        self._factory = factory
        self._transactions = transactions
        self._expenses = expenses

    # --- Goals ------------------------------------------------------------------------

    def goals(self, *, today: date | None = None) -> list[GoalRead]:
        """Every goal, the nearest target date first."""
        with self._factory() as session:
            return [
                _to_read(goal, today or date.today())
                for goal in CommitmentRepository(session).goals()
            ]

    def goal(self, goal_id: int, *, today: date | None = None) -> GoalRead:
        with self._factory() as session:
            return _to_read(_require(session, goal_id), today or date.today())

    def create(self, data: GoalInput) -> int:
        with session_scope(self._factory) as session:
            goal = FinancialGoal(**data.model_dump())
            session.add(goal)
            session.flush()
            record_audit(session, AuditAction.CREATE, _TABLE, goal.id, None, column_values(goal))
            return goal.id

    def update(self, goal_id: int, data: GoalInput) -> None:
        with session_scope(self._factory) as session:
            goal = _require(session, goal_id)
            old = column_values(goal)
            for name, value in data.model_dump().items():
                setattr(goal, name, value)
            if _saved(goal) < 0:
                raise ValidationError("More has been taken out than this goal would then hold")
            session.flush()
            record_audit(session, AuditAction.UPDATE, _TABLE, goal_id, old, column_values(goal))

    def set_status(self, goal_id: int, status: GoalStatus) -> None:
        with session_scope(self._factory) as session:
            goal = _require(session, goal_id)
            old = column_values(goal)
            goal.status = status
            record_audit(session, AuditAction.UPDATE, _TABLE, goal_id, old, column_values(goal))

    def delete(self, goal_id: int, *, confirmed: bool = False) -> None:
        with session_scope(self._factory) as session:
            goal = _require(session, goal_id)
            if not confirmed:
                raise ConfirmationRequiredError(
                    f"Delete “{goal.name}” and its progress? Transactions are kept."
                )
            record_audit(session, AuditAction.DELETE, _TABLE, goal_id, column_values(goal), None)
            session.delete(goal)

    # --- Contributions ----------------------------------------------------------------

    def contribute(
        self, goal_id: int, amount_minor: int, on: date, *, notes: str | None = None
    ) -> None:
        """Note money put aside, without recording a transaction."""
        require_amount_minor(amount_minor, field="Amount")
        self._add(goal_id, amount_minor, on, notes)

    def withdraw(
        self, goal_id: int, amount_minor: int, on: date, *, notes: str | None = None
    ) -> None:
        """Note money taken back out. A goal can never hold less than nothing."""
        require_amount_minor(amount_minor, field="Amount")
        with self._factory() as session:
            saved = _saved(_require(session, goal_id))
        if amount_minor > saved:
            raise ValidationError(f"This goal only holds {format_inr(saved)}", field="amount")
        self._add(goal_id, -amount_minor, on, notes)

    def pay(
        self,
        goal_id: int,
        *,
        amount_minor: int,
        paid_on: date,
        account_id: int,
        envelope_id: int | None = None,
    ) -> TransactionRead:
        """Record an instalment as an expense that also counts towards the goal."""
        with self._factory() as session:
            name = _require(session, goal_id).name
        entry = self._expenses.prepare(
            account_id=account_id,
            envelope_id=envelope_id,
            amount_minor=amount_minor,
            spent_on=paid_on,
            title=name,
        )
        return self._transactions.create(entry, TransactionLinks(goal_id=goal_id))

    def link(self, goal_id: int, transaction_id: int) -> TransactionRead:
        """Count a payment or transfer that is already recorded."""
        return self._transactions.relink(transaction_id, goal_id=goal_id)

    def remove_contribution(self, contribution_id: int, *, confirmed: bool = False) -> None:
        """Take a contribution off its goal. A linked transaction stays in the ledger.

        One without a transaction is gone for good, so that has to be confirmed.
        """
        with self._factory() as session:
            row = CommitmentRepository(session).contribution(contribution_id)
            if row is None:
                raise NotFoundError("That contribution no longer exists")
            transaction_id, goal, amount = row.transaction_id, row.goal, row.amount_minor
            if amount > _saved(goal):
                raise ValidationError("Remove the later withdrawal first")
        if transaction_id is not None:
            self._transactions.relink(transaction_id, goal_id=None)
            return
        if not confirmed:
            raise ConfirmationRequiredError(
                f"Delete this entry of {format_inr(amount)} from the goal? This cannot be undone."
            )
        with session_scope(self._factory) as session:
            row = session.get_one(GoalContribution, contribution_id)
            old = column_values(row)
            record_audit(session, AuditAction.DELETE, _CONTRIBUTIONS, row.id, old, None)
            session.delete(row)

    def _add(self, goal_id: int, amount_minor: int, on: date, notes: str | None) -> None:
        with session_scope(self._factory) as session:
            _require(session, goal_id)
            row = GoalContribution(
                goal_id=goal_id, contribution_date=on, amount_minor=amount_minor, notes=notes
            )
            session.add(row)
            session.flush()
            new = column_values(row)
            record_audit(session, AuditAction.CREATE, _CONTRIBUTIONS, row.id, None, new)


def _require(session: Session, goal_id: int) -> FinancialGoal:
    goal = CommitmentRepository(session).goal(goal_id)
    if goal is None:
        raise NotFoundError("That goal no longer exists")
    return goal


def _saved(goal: FinancialGoal) -> int:
    return goal.initial_amount_minor + sum(row.amount_minor for row in goal.contributions)


def _months_left(goal: FinancialGoal, today: date) -> int | None:
    """Months in which money can still be put in, counting this one until it has been.

    ``None`` without a target date. At least 1, so that a late goal needs the rest now.
    """
    if goal.target_date is None:
        return None
    gap = (goal.target_date.year - today.year) * 12 + goal.target_date.month - today.month
    return max(1, gap if _contributed_in(goal, today) else gap + 1)


def _contributed_in(goal: FinancialGoal, month: date) -> bool:
    return any(
        row.amount_minor > 0
        and (row.contribution_date.year, row.contribution_date.month) == (month.year, month.month)
        for row in goal.contributions
    )


def _to_read(goal: FinancialGoal, today: date) -> GoalRead:
    saved = _saved(goal)
    remaining = max(0, goal.target_amount_minor - saved)
    months = _months_left(goal, today)
    # Rounded up to a whole paisa, so the target is reached and not just missed.
    required = None if months is None else -(-remaining // months)
    planned = goal.monthly_contribution_minor or 0
    payments_left = -(-remaining // planned) if planned else None
    return GoalRead(
        id=goal.id,
        name=goal.name,
        goal_type=goal.goal_type,
        target_amount_minor=goal.target_amount_minor,
        initial_amount_minor=goal.initial_amount_minor,
        monthly_contribution_minor=goal.monthly_contribution_minor,
        start_date=goal.start_date,
        target_date=goal.target_date,
        status=goal.status,
        notes=goal.notes,
        saved_minor=saved,
        remaining_minor=remaining,
        progress_percent=percent_of(saved, goal.target_amount_minor),
        is_complete=remaining == 0,
        is_late=bool(remaining and goal.target_date and goal.target_date < today),
        required_monthly_minor=required,
        payments_left=payments_left,
        finishes_in=_finish_month(goal, today, payments_left),
        is_on_track=None if required is None or not planned else planned >= required,
        contributions=[
            ContributionRead.model_validate(row)
            for row in sorted(
                goal.contributions, key=lambda r: (r.contribution_date, r.id), reverse=True
            )
        ],
    )


def _finish_month(goal: FinancialGoal, today: date, payments_left: int | None) -> date | None:
    """``None`` without a plan, when finished, or when it is more than a century away."""
    if not payments_left or payments_left > 1_200:
        return None
    next_payment = 1 if _contributed_in(goal, today) else 0
    return add_months(today.replace(day=1), payments_left - 1 + next_payment)
