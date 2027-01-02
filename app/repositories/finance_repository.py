"""All finance queries. Callers own the session and the transaction."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date

from sqlalchemy import ColumnElement, Select, and_, case, func, or_, select
from sqlalchemy.orm import Session, joinedload, selectinload

from app.core.constants import (
    INFLOW_TYPES,
    MOVEMENT_TYPES,
    SPENDING_TYPES,
    Justification,
    Necessity,
    SystemCategory,
    TransactionStatus,
    TransactionType,
)
from app.core.date_utils import DateRange
from app.models import (
    Account,
    AuditLog,
    Envelope,
    FinanceCategory,
    FinanceTransaction,
    RecurringTransaction,
    TransactionTag,
)
from app.schemas.finance import TransactionFilter

_T = FinanceTransaction
_COMPLETED = _T.status == TransactionStatus.COMPLETED
# SQLite allows a limited number of values in one IN (...).
_ID_BATCH = 500


@dataclass(frozen=True, slots=True)
class Flow:
    """The total of all transactions that share a type and the same two ends."""

    transaction_type: TransactionType
    account_id: int
    envelope_id: int | None
    to_account_id: int | None
    to_envelope_id: int | None
    amount_minor: int


@dataclass(frozen=True, slots=True)
class SearchTotals:
    count: int
    inflow_minor: int
    outflow_minor: int
    transfer_minor: int


class FinanceRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    # --- Reference data ---------------------------------------------------------------

    def accounts(self) -> Sequence[Account]:
        return self.session.scalars(
            select(Account)
            .where(Account.is_active)
            .options(selectinload(Account.envelopes))
            .order_by(Account.sort_order, Account.id)
        ).all()

    def account(self, account_id: int) -> Account | None:
        return self.session.get(Account, account_id)

    def envelope(self, envelope_id: int) -> Envelope | None:
        return self.session.get(Envelope, envelope_id)

    def categories(self) -> Sequence[FinanceCategory]:
        return self.session.scalars(
            select(FinanceCategory)
            .where(FinanceCategory.is_active)
            .order_by(FinanceCategory.sort_order, FinanceCategory.name)
        ).all()

    def category(self, category_id: int) -> FinanceCategory | None:
        return self.session.get(FinanceCategory, category_id)

    def system_category(self, key: SystemCategory) -> FinanceCategory | None:
        return self.session.scalars(select(FinanceCategory).filter_by(system_key=key)).one_or_none()

    # --- Single transactions ----------------------------------------------------------

    def get(self, transaction_id: int) -> FinanceTransaction | None:
        return self.session.get(FinanceTransaction, transaction_id)

    def get_many(self, transaction_ids: Iterable[int]) -> list[FinanceTransaction]:
        ids = list(dict.fromkeys(transaction_ids))
        found: list[FinanceTransaction] = []
        for start in range(0, len(ids), _ID_BATCH):
            batch = ids[start : start + _ID_BATCH]
            found += self.session.scalars(select(_T).where(_T.id.in_(batch)).order_by(_T.id))
        return found

    def add(self, row: FinanceTransaction | RecurringTransaction | AuditLog) -> None:
        self.session.add(row)

    def delete(self, row: FinanceTransaction | RecurringTransaction) -> None:
        self.session.delete(row)

    def recurring(self, recurring_id: int) -> RecurringTransaction | None:
        return self.session.get(RecurringTransaction, recurring_id)

    def find_recurring(
        self, title: str, transaction_type: TransactionType, account_id: int
    ) -> RecurringTransaction | None:
        return self.session.scalars(
            select(RecurringTransaction)
            .where(
                RecurringTransaction.is_active,
                RecurringTransaction.transaction_type == transaction_type,
                RecurringTransaction.account_id == account_id,
                func.lower(RecurringTransaction.title) == func.lower(title),
            )
            .order_by(RecurringTransaction.id)
            .limit(1)
        ).one_or_none()

    def recurring_in_use(self, recurring_id: int) -> bool:
        return (
            self.session.scalar(select(_T.id).where(_T.recurring_id == recurring_id).limit(1))
            is not None
        )

    def tags(self, tag_ids: Iterable[int]) -> list[TransactionTag]:
        return list(
            self.session.scalars(select(TransactionTag).where(TransactionTag.id.in_(tag_ids)))
        )

    def tags_named(self, names: Iterable[str]) -> list[TransactionTag]:
        """The tags with these names, creating any that are new."""
        wanted = [name for name in dict.fromkeys(names) if name]
        found = {
            tag.name: tag
            for tag in self.session.scalars(
                select(TransactionTag).where(TransactionTag.name.in_(wanted))
            )
        }
        return [found.get(name) or TransactionTag(name=name) for name in wanted]

    # --- Search -----------------------------------------------------------------------

    def search(self, filters: TransactionFilter, *, offset: int, limit: int) -> Sequence[_T]:
        query: Select[tuple[_T]] = (
            select(_T)
            .where(*_conditions(filters))
            .options(
                joinedload(_T.account),
                joinedload(_T.to_account),
                joinedload(_T.envelope),
                joinedload(_T.to_envelope),
                joinedload(_T.category),
                selectinload(_T.tags),
            )
            .order_by(_T.transaction_date.desc(), _T.id.desc())
            .offset(offset)
            .limit(limit)
        )
        return self.session.scalars(query).all()

    def search_totals(self, filters: TransactionFilter) -> SearchTotals:
        """Count every match and total the completed ones, seen from the filtered side."""
        inflow, outflow = _direction(filters)
        moved = and_(_T.transaction_type.in_(MOVEMENT_TYPES), ~inflow, ~outflow)

        def total(condition: ColumnElement[bool]) -> ColumnElement[int]:
            matched = case((and_(_COMPLETED, condition), _T.amount_minor), else_=0)
            return func.coalesce(func.sum(matched), 0)

        row = self.session.execute(
            select(func.count(_T.id), total(inflow), total(outflow), total(moved)).where(
                *_conditions(filters)
            )
        ).one()
        return SearchTotals(*row)

    # --- Totals (completed transactions only) -----------------------------------------

    def flows(self, *, start: date | None = None, end: date | None = None) -> list[Flow]:
        keys = (
            _T.transaction_type,
            _T.account_id,
            _T.envelope_id,
            _T.to_account_id,
            _T.to_envelope_id,
        )
        query = select(*keys, func.sum(_T.amount_minor)).where(_COMPLETED).group_by(*keys)
        if start is not None:
            query = query.where(_T.transaction_date >= start)
        if end is not None:
            query = query.where(_T.transaction_date <= end)
        return [Flow(*row) for row in self.session.execute(query)]

    def spending(self, period: DateRange) -> Sequence[_T]:
        """Every expense and card purchase, oldest first."""
        return self.session.scalars(
            select(_T)
            .where(*_spending_in(period))
            .options(joinedload(_T.category), selectinload(_T.tags))
            .order_by(_T.transaction_date, _T.id)
        ).all()

    def earned_income(self, period: DateRange) -> int:
        total = self.session.scalar(
            select(func.sum(_T.amount_minor)).where(
                _COMPLETED,
                _T.transaction_type == TransactionType.INCOME,
                _T.transaction_date.between(period.start, period.end),
            )
        )
        return total or 0

    def spending_by_class(self, period: DateRange) -> list[tuple[Necessity, Justification, int]]:
        keys = (_T.necessity, _T.justification)
        query = (
            select(*keys, func.sum(_T.amount_minor)).where(*_spending_in(period)).group_by(*keys)
        )
        return [(row[0], row[1], row[2]) for row in self.session.execute(query)]

    def spending_by_category(self, period: DateRange) -> list[tuple[int | None, str | None, int]]:
        total = func.sum(_T.amount_minor)
        query = (
            select(_T.category_id, FinanceCategory.name, total)
            .outerjoin(FinanceCategory, _T.category_id == FinanceCategory.id)
            .where(*_spending_in(period))
            .group_by(_T.category_id, FinanceCategory.name)
            .order_by(total.desc(), FinanceCategory.name)
        )
        return [(row[0], row[1], row[2]) for row in self.session.execute(query)]

    def credits_by_category(
        self, period: DateRange
    ) -> list[tuple[TransactionType, str | None, bool, int]]:
        """Non-spending totals as (type, category system key, is recurring, amount)."""
        recurring = _T.recurring_id.is_not(None)
        keys = (_T.transaction_type, FinanceCategory.system_key, recurring)
        query = (
            select(*keys, func.sum(_T.amount_minor))
            .outerjoin(FinanceCategory, _T.category_id == FinanceCategory.id)
            .where(
                _COMPLETED,
                _T.transaction_type.not_in(SPENDING_TYPES),
                _T.transaction_date.between(period.start, period.end),
            )
            .group_by(*keys)
        )
        return [(row[0], row[1], bool(row[2]), row[3]) for row in self.session.execute(query)]

    def entry_span(self, until: date) -> DateRange | None:
        """From the first completed entry of any kind to the last one up to ``until``."""
        first, last = self.session.execute(
            select(func.min(_T.transaction_date), func.max(_T.transaction_date)).where(
                _COMPLETED, _T.transaction_date <= until
            )
        ).one()
        return None if first is None else DateRange(first, last)

    def daily_spending(self, period: DateRange, category: str | None = None) -> dict[date, int]:
        """Spending on each day that has any, in one category if it is named."""
        query = (
            select(_T.transaction_date, func.sum(_T.amount_minor))
            .where(*_spending_in(period))
            .group_by(_T.transaction_date)
        )
        if category is not None:
            query = query.join(FinanceCategory, _T.category_id == FinanceCategory.id).where(
                FinanceCategory.name == category
            )
        return {row[0]: row[1] for row in self.session.execute(query)}

    def daily_totals(self, period: DateRange) -> list[tuple[date, int, int]]:
        """(day, earned income, spending) for days that have either."""
        income = case(
            (_T.transaction_type == TransactionType.INCOME, _T.amount_minor),
            else_=0,
        )
        spending = case((_T.transaction_type.in_(SPENDING_TYPES), _T.amount_minor), else_=0)
        query = (
            select(_T.transaction_date, func.sum(income), func.sum(spending))
            .where(
                _COMPLETED,
                _T.transaction_type.in_(SPENDING_TYPES | {TransactionType.INCOME}),
                _T.transaction_date.between(period.start, period.end),
            )
            .group_by(_T.transaction_date)
            .order_by(_T.transaction_date)
        )
        return [(row[0], row[1], row[2]) for row in self.session.execute(query)]


def _spending_in(period: DateRange) -> tuple[ColumnElement[bool], ...]:
    return (
        _COMPLETED,
        _T.transaction_type.in_(SPENDING_TYPES),
        _T.transaction_date.between(period.start, period.end),
    )


def _direction(filters: TransactionFilter) -> tuple[ColumnElement[bool], ColumnElement[bool]]:
    """Conditions for "this is an inflow" and "this is an outflow".

    The same rule as ``transaction_service.split_direction``, in SQL.
    """
    inflow: ColumnElement[bool] = _T.transaction_type.in_(INFLOW_TYPES)
    outflow: ColumnElement[bool] = _T.transaction_type.in_(SPENDING_TYPES)
    movement = _T.transaction_type.in_(MOVEMENT_TYPES)
    leaves: ColumnElement[bool]
    arrives: ColumnElement[bool]
    if filters.envelope_id is not None:
        leaves = func.coalesce(_T.envelope_id == filters.envelope_id, False)
        arrives = func.coalesce(_T.to_envelope_id == filters.envelope_id, False)
    elif filters.account_id is not None:
        leaves = _T.account_id == filters.account_id
        arrives = func.coalesce(_T.to_account_id == filters.account_id, False)
    else:
        return inflow, outflow
    return (
        or_(inflow, and_(movement, arrives, ~leaves)),
        or_(outflow, and_(movement, leaves, ~arrives)),
    )


def _conditions(filters: TransactionFilter) -> list[ColumnElement[bool]]:
    conditions: list[ColumnElement[bool]] = []
    if filters.text:
        conditions.append(
            or_(
                _T.title.icontains(filters.text, autoescape=True),
                _T.merchant.icontains(filters.text, autoescape=True),
            )
        )
    if filters.title:
        conditions.append(_T.title.icontains(filters.title, autoescape=True))
    if filters.merchant:
        conditions.append(_T.merchant.icontains(filters.merchant, autoescape=True))
    if filters.date_from:
        conditions.append(_T.transaction_date >= filters.date_from)
    if filters.date_to:
        conditions.append(_T.transaction_date <= filters.date_to)
    if filters.transaction_type:
        conditions.append(_T.transaction_type == filters.transaction_type)
    if filters.category_id is not None:
        conditions.append(_T.category_id == filters.category_id)
    if filters.account_id is not None:
        conditions.append(
            or_(_T.account_id == filters.account_id, _T.to_account_id == filters.account_id)
        )
    if filters.envelope_id is not None:
        conditions.append(
            or_(_T.envelope_id == filters.envelope_id, _T.to_envelope_id == filters.envelope_id)
        )
    if filters.necessity or filters.justification:
        # Other types carry the default values, which would otherwise match.
        conditions.append(_T.transaction_type.in_(SPENDING_TYPES))
    if filters.necessity:
        conditions.append(_T.necessity == filters.necessity)
    if filters.justification:
        conditions.append(_T.justification == filters.justification)
    if filters.payment_method:
        conditions.append(_T.payment_method == filters.payment_method)
    if filters.min_amount_minor is not None:
        conditions.append(_T.amount_minor >= filters.min_amount_minor)
    if filters.max_amount_minor is not None:
        conditions.append(_T.amount_minor <= filters.max_amount_minor)
    if filters.is_recurring is not None:
        linked = _T.recurring_id.is_not(None)
        conditions.append(linked if filters.is_recurring else ~linked)
    return conditions
