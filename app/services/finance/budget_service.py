"""Income allocation: the 50/30/20 analysis, custom profiles and monthly budgets.

The current month always follows the active profile. Once a month is over, its split is
copied into ``monthly_budgets`` and no profile change can reach it: every change to a
profile first closes the months that came before.

Needs and wants are what left the needs (Family) and wants (Personal) envelopes. A credit
card bill counts when it is paid from one of them, and card purchases, which are in no
envelope, are left out, so nothing is counted twice.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime

from sqlalchemy.orm import Session, sessionmaker

from app.core.constants import (
    SPENDING_TYPES,
    AuditAction,
    BudgetBucket,
    BudgetStatus,
    CategoryType,
    TransactionType,
)
from app.core.date_utils import DateRange, month_range
from app.core.exceptions import ConfirmationRequiredError, NotFoundError, ValidationError
from app.core.money_utils import percent_of, split_by_bp
from app.database.session import session_scope
from app.models import AllocationProfile, AllocationRule, MonthlyBudget
from app.repositories.budget_repository import BudgetRepository
from app.repositories.finance_repository import FinanceRepository
from app.schemas.planning import (
    AnalysisRow,
    BudgetAnalysis,
    BudgetLine,
    MonthBudget,
    ProfileInput,
    ProfileRead,
    SliceInput,
    SliceRead,
)
from app.services.audit import Snapshot, record_audit

_NEEDS, _WANTS, _SAVINGS = BudgetBucket.NEEDS, BudgetBucket.WANTS, BudgetBucket.SAVINGS
DEFAULT_TARGET_BP: Mapping[BudgetBucket, int] = {_NEEDS: 5_000, _WANTS: 3_000, _SAVINGS: 2_000}
_TABLE = AllocationProfile.__tablename__

# A starting point for a new profile: name, percent, and the default categories it covers.
_TEMPLATE: tuple[tuple[str, int, BudgetBucket | None, tuple[str, ...]], ...] = (
    (
        "Essentials",
        4_000,
        None,
        (
            "Groceries",
            "Rent & Housing",
            "Utilities",
            "Mobile & Internet",
            "Fuel & Transport",
            "Medical",
            "Insurance",
            "Loan & EMI",
        ),
    ),
    ("Savings", 2_000, _SAVINGS, ()),
    ("Emergency", 1_000, None, ()),
    ("Family", 1_000, None, ("Family Support",)),
    ("Learning", 1_000, None, ("Education & Courses",)),
    (
        "Lifestyle",
        500,
        None,
        (
            "Gym & Fitness",
            "Dining Out",
            "Shopping",
            "Subscriptions",
            "Entertainment",
            "Travel",
            "Gifts & Donations",
        ),
    ),
    ("Other", 500, None, ("Household Items", "Fees & Charges", "Hand Expense", "Other Expense")),
)


def budget_status(spent_minor: int, allocated_minor: int) -> BudgetStatus:
    """Under 70% comfortable, 70 to under 90% approaching, 90 to 100% near, above overspent."""
    if spent_minor > allocated_minor:
        return BudgetStatus.OVERSPENT
    # Whole-number comparison, so 89.99% never rounds up to the next band.
    if allocated_minor and spent_minor * 10 >= allocated_minor * 9:
        return BudgetStatus.NEAR_LIMIT
    if allocated_minor and spent_minor * 10 >= allocated_minor * 7:
        return BudgetStatus.APPROACHING
    return BudgetStatus.COMFORTABLE


class BudgetService:
    def __init__(self, factory: sessionmaker[Session]) -> None:
        self._factory = factory

    # --- Profiles ---------------------------------------------------------------------

    def profiles(self) -> list[ProfileRead]:
        with self._factory() as session:
            return [_profile_read(row) for row in BudgetRepository(session).profiles()]

    def template(self, name: str) -> ProfileInput:
        """A seven-way split to start a new profile from."""
        with self._factory() as session:
            ids = {
                category.name: category.id
                for category in FinanceRepository(session).categories()
                if category.category_type is CategoryType.EXPENSE
            }
        return ProfileInput(
            name=name,
            slices=tuple(
                SliceInput(
                    name=title,
                    percent_bp=percent,
                    bucket=bucket,
                    category_ids=tuple(ids[c] for c in categories if c in ids),
                )
                for title, percent, bucket, categories in _TEMPLATE
            ),
        )

    def create_profile(self, data: ProfileInput) -> int:
        with session_scope(self._factory) as session:
            profile = AllocationProfile(is_active=False, is_system=False)
            self._apply(session, profile, data)
            new = _profile_values(profile)
            record_audit(session, AuditAction.CREATE, _TABLE, profile.id, None, new)
            return profile.id

    def update_profile(
        self, profile_id: int, data: ProfileInput, *, today: date | None = None
    ) -> None:
        """Change a profile from the current month on. Past months are closed first."""
        with session_scope(self._factory) as session:
            profile = _require(session, profile_id)
            _close_past_months(session, today or date.today())
            old = _profile_values(profile)
            self._apply(session, profile, data)
            new = _profile_values(profile)
            record_audit(session, AuditAction.UPDATE, _TABLE, profile_id, old, new)

    def activate(self, profile_id: int, *, today: date | None = None) -> None:
        """Use a profile from the current month on. Past months are closed first."""
        with session_scope(self._factory) as session:
            profile = _require(session, profile_id)
            current = BudgetRepository(session).active_profile()
            if current is profile:
                return
            _close_past_months(session, today or date.today())
            if current is not None:
                current.is_active = False
                session.flush()  # Only one may be active at any moment.
            profile.is_active = True
            record_audit(
                session,
                AuditAction.UPDATE,
                _TABLE,
                profile_id,
                {"active_profile_id": current.id if current else None},
                {"active_profile_id": profile_id},
            )

    def delete_profile(self, profile_id: int, *, confirmed: bool = False) -> None:
        with session_scope(self._factory) as session:
            profile = _require(session, profile_id)
            if profile.is_active:
                raise ValidationError("Switch to another profile before deleting this one")
            if profile.is_system:
                raise ValidationError(f"“{profile.name}” is built in and cannot be deleted")
            if not confirmed:
                raise ConfirmationRequiredError(
                    f"Delete the profile “{profile.name}”? Budgets of past months are kept."
                )
            old = _profile_values(profile)
            record_audit(session, AuditAction.DELETE, _TABLE, profile_id, old, None)
            session.delete(profile)

    @staticmethod
    def _apply(session: Session, profile: AllocationProfile, data: ProfileInput) -> None:
        same_name = BudgetRepository(session).profile_named(data.name)
        if same_name is not None and same_name is not profile:
            raise ValidationError(f"There is already a profile called “{data.name}”")
        repo = FinanceRepository(session)
        for part in data.slices:
            for category_id in part.category_ids:
                category = repo.category(category_id)
                if category is None or category.category_type is not CategoryType.EXPENSE:
                    raise ValidationError(f"“{part.name}” can only follow expense categories")
        profile.name = data.name
        session.add(profile)
        profile.rules.clear()
        session.flush()  # Frees the old slice names before they are used again.
        profile.rules = [
            AllocationRule(
                name=part.name,
                percent_bp=part.percent_bp,
                bucket=part.bucket,
                category_ids=list(part.category_ids) or None,
                sort_order=order,
            )
            for order, part in enumerate(data.slices)
        ]
        session.flush()

    # --- Monthly budgets --------------------------------------------------------------

    def close_past_months(self, *, today: date | None = None) -> int:
        """Freeze the budget of every past month not frozen yet. Returns how many."""
        with session_scope(self._factory) as session:
            return _close_past_months(session, today or date.today())

    def month(self, month: date, *, today: date | None = None) -> MonthBudget:
        """Allocated against actual for the month containing ``month``."""
        self.close_past_months(today=today)
        with self._factory() as session:
            return month_budget(session, month)

    def peek(self, month: date) -> MonthBudget:
        """Like :meth:`month`, without closing past months first. It changes nothing."""
        with self._factory() as session:
            return month_budget(session, month)

    def use_recorded_income(self, month: date) -> None:
        """Divide a closed month's income again after income was added or corrected.

        The percentages stay exactly as they were frozen. Only the user asks for this.
        """
        with session_scope(self._factory) as session:
            repo = BudgetRepository(session)
            rows = repo.budget(month)
            if not rows:
                raise NotFoundError("That month has no closed budget")
            income = FinanceRepository(session).earned_income(month_range(month))
            old = rows[0].income_minor
            shares = split_by_bp(income, [row.percent_bp for row in rows])
            for row, share in zip(rows, shares, strict=True):
                row.income_minor, row.allocated_minor = income, share
            record_audit(
                session,
                AuditAction.UPDATE,
                MonthlyBudget.__tablename__,
                rows[0].id,
                {"month": month.replace(day=1), "income_minor": old},
                {"month": month.replace(day=1), "income_minor": income},
            )

    @staticmethod
    def preview(income_minor: int, percentages_bp: Sequence[int]) -> list[int]:
        """What each share of an income would be, also while the total is not yet 100%."""
        return split_by_bp(income_minor, percentages_bp)

    # --- 50/30/20 analysis ------------------------------------------------------------

    def analysis(self, year: int) -> BudgetAnalysis:
        """Twelve monthly rows and their total, laid out like the datasheet."""
        with self._factory() as session:
            buckets = BudgetRepository(session).envelope_buckets()
            repo = FinanceRepository(session)
            rows = []
            totals = [0, 0, 0, 0]
            for number in range(1, 13):
                period = month_range(date(year, number, 1))
                spent = _envelope_spending(repo, buckets, period)
                income = repo.earned_income(period)
                figures = [income, spent.needs, spent.wants, spent.outside]
                rows.append(_analysis_row(period.start, *figures))
                totals = [total + figure for total, figure in zip(totals, figures, strict=True)]
            active = BudgetRepository(session).active_profile()
            target = {rule.bucket: rule.percent_bp for rule in (active.rules if active else ())}
        full_split = set(target) == set(BudgetBucket)
        return BudgetAnalysis(
            year=year,
            months=rows,
            total=_analysis_row(None, *totals),
            target_bp=(
                {bucket: target[bucket] for bucket in BudgetBucket}
                if full_split
                else dict(DEFAULT_TARGET_BP)
            ),
        )


# --- Working out one month ------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Slice:
    name: str
    percent_bp: int
    bucket: BudgetBucket | None
    category_ids: tuple[int, ...]


@dataclass(slots=True)
class _EnvelopeSpending:
    needs: int = 0
    wants: int = 0
    outside: int = 0


def _slice(row: AllocationRule | MonthlyBudget) -> _Slice:
    return _Slice(row.name, row.percent_bp, row.bucket, tuple(row.category_ids or ()))


def month_budget(session: Session, month: date) -> MonthBudget:
    """The frozen budget of a month if it has one, otherwise the active profile's."""
    repo, finance = BudgetRepository(session), FinanceRepository(session)
    period = month_range(month)
    recorded = finance.earned_income(period)
    frozen = repo.budget(month)
    if frozen:
        source = frozen[0].source_profile_id
        profile = repo.profile(source) if source is not None else None
        income = frozen[0].income_minor
        slices = [_slice(row) for row in frozen]
        shares = [row.allocated_minor for row in frozen]
    else:
        profile = repo.active_profile()
        income = recorded
        slices = [_slice(row) for row in profile.rules] if profile else []
        shares = split_by_bp(income, [part.percent_bp for part in slices])

    in_envelopes = _envelope_spending(finance, repo.envelope_buckets(), period)
    by_category: dict[int | None, int] = {}
    for category_id, _name, amount in finance.spending_by_category(period):
        by_category[category_id] = amount
    follows_envelopes = any(part.bucket in (_NEEDS, _WANTS) for part in slices)
    if follows_envelopes:
        spent = in_envelopes.needs + in_envelopes.wants
        untracked = in_envelopes.outside
        followed = {part.bucket for part in slices}
        untracked += in_envelopes.needs if _NEEDS not in followed else 0
        untracked += in_envelopes.wants if _WANTS not in followed else 0
    else:
        spent = sum(by_category.values())
        covered = {category for part in slices for category in part.category_ids}
        untracked = sum(a for category, a in by_category.items() if category not in covered)

    lines = []
    for part, allocated in zip(slices, shares, strict=True):
        actual: int | None
        if part.bucket is _SAVINGS:
            actual = recorded - spent
        elif part.bucket is not None:
            actual = in_envelopes.needs if part.bucket is _NEEDS else in_envelopes.wants
        elif part.category_ids:
            actual = sum(by_category.get(category, 0) for category in part.category_ids)
        else:
            actual = None
        # Before any income is recorded there is nothing to have overspent.
        rated = actual is not None and part.bucket is not _SAVINGS and income > 0
        lines.append(
            BudgetLine(
                name=part.name,
                percent_bp=part.percent_bp,
                bucket=part.bucket,
                category_ids=part.category_ids,
                allocated_minor=allocated,
                actual_minor=actual,
                remaining_minor=None if actual is None else allocated - actual,
                used_percent=None if actual is None else percent_of(actual, allocated),
                status=budget_status(actual or 0, allocated) if rated else None,
            )
        )
    return MonthBudget(
        month=period.start,
        profile_name=profile.name if profile else None,
        is_closed=bool(frozen),
        income_minor=income,
        recorded_income_minor=recorded,
        lines=lines,
        untracked_minor=untracked,
    )


def _envelope_spending(
    repo: FinanceRepository, buckets: Mapping[int, BudgetBucket], period: DateRange
) -> _EnvelopeSpending:
    spent = _EnvelopeSpending()
    counted = (SPENDING_TYPES - {TransactionType.CREDIT_CARD_SPEND}) | {
        TransactionType.CARD_SETTLEMENT
    }
    for flow in repo.flows(start=period.start, end=period.end):
        if flow.transaction_type not in counted:
            continue
        bucket = buckets.get(flow.envelope_id) if flow.envelope_id is not None else None
        if bucket is _NEEDS:
            spent.needs += flow.amount_minor
        elif bucket is _WANTS:
            spent.wants += flow.amount_minor
        else:
            spent.outside += flow.amount_minor
    return spent


def _analysis_row(
    month: date | None, income: int, needs: int, wants: int, outside: int
) -> AnalysisRow:
    savings = income - needs - wants
    return AnalysisRow(
        month=month,
        income_minor=income,
        needs_minor=needs,
        wants_minor=wants,
        savings_minor=savings,
        needs_percent=percent_of(needs, income),
        wants_percent=percent_of(wants, income),
        savings_percent=percent_of(savings, income),
        outside_minor=outside,
    )


# --- Closing months -------------------------------------------------------------------


def _close_past_months(session: Session, today: date) -> int:
    """Copy the active profile into every past month that has entries but no budget.

    Existing rows are never touched.
    """
    repo, finance = BudgetRepository(session), FinanceRepository(session)
    done = repo.budgeted_months()
    waiting = [m for m in repo.months_with_activity(today.replace(day=1)) if m not in done]
    profile = repo.active_profile()
    if not waiting or profile is None:
        return 0
    slices = [_slice(rule) for rule in profile.rules]
    closed_at = datetime.now(UTC).replace(tzinfo=None)
    for month in waiting:
        income = finance.earned_income(month_range(month))
        shares = split_by_bp(income, [part.percent_bp for part in slices])
        for part, allocated in zip(slices, shares, strict=True):
            session.add(
                MonthlyBudget(
                    year=month.year,
                    month=month.month,
                    name=part.name,
                    bucket=part.bucket,
                    percent_bp=part.percent_bp,
                    category_ids=list(part.category_ids) or None,
                    income_minor=income,
                    allocated_minor=allocated,
                    source_profile_id=profile.id,
                    closed_at=closed_at,
                )
            )
        session.flush()
    return len(waiting)


# --- Profiles -------------------------------------------------------------------------


def _require(session: Session, profile_id: int) -> AllocationProfile:
    profile = BudgetRepository(session).profile(profile_id)
    if profile is None:
        raise NotFoundError("That profile no longer exists")
    return profile


def _profile_read(row: AllocationProfile) -> ProfileRead:
    return ProfileRead(
        id=row.id,
        name=row.name,
        is_active=row.is_active,
        is_system=row.is_system,
        slices=tuple(
            SliceRead(
                name=rule.name,
                percent_bp=rule.percent_bp,
                bucket=rule.bucket,
                category_ids=tuple(rule.category_ids or ()),
            )
            for rule in row.rules
        ),
    )


def _profile_values(row: AllocationProfile) -> Snapshot:
    return _profile_read(row).model_dump(mode="json")
