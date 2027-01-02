"""Finds avoidable spending.

Confirmed waste is what the user marked unwanted. Suspected waste is what the rules below
point at among expenses the user has not judged yet. The two never overlap, and marking an
expense as justified clears it for good.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass
from datetime import date, timedelta

from sqlalchemy.orm import Session, sessionmaker

from app.core.constants import (
    BudgetBucket,
    Frequency,
    Justification,
    Necessity,
    WasteRule,
)
from app.core.date_utils import DateRange, add_months, month_range
from app.core.money_utils import format_inr, percent_of
from app.models import FinanceTransaction
from app.repositories.budget_repository import BudgetRepository
from app.repositories.commitment_repository import CommitmentRepository
from app.repositories.finance_repository import FinanceRepository
from app.schemas.planning import (
    AvoidableExpense,
    MonthBudget,
    WasteFlag,
    WasteItem,
    WasteReport,
)
from app.services.finance.budget_service import month_budget
from app.services.finance.expense_service import ExpenseService
from app.services.finance.schedule import monthly_equivalent

BASELINE_MONTHS = 3
TOP_COUNT = 5
IMPULSE_TAG = "impulse"
# Named fees only, so that school or doctor's fees are not caught.
_FEE = re.compile(
    r"\b(convenience|platform|processing|handling|surge|late|penalty|cancellation|overdue"
    r"|internet handling)\s+(payment\s+)?(fees?|charges?)\b",
    re.IGNORECASE,
)
_FEE_CATEGORY = "fees & charges"


@dataclass(frozen=True, slots=True)
class WasteLimits:
    """Where each rule draws the line."""

    small_amount_minor: int = 30_000
    small_count: int = 5
    duplicate_days: int = 3
    spike_percent: int = 150
    spike_minimum_minor: int = 50_000


class WasteAnalysisService:
    def __init__(
        self,
        factory: sessionmaker[Session],
        expenses: ExpenseService,
        limits: WasteLimits | None = None,
    ) -> None:
        self._factory = factory
        self._expenses = expenses
        self._limits = limits or WasteLimits()

    def mark_unwanted(self, transaction_ids: Collection[int]) -> int:
        return self._expenses.classify(transaction_ids, justification=Justification.UNWANTED)

    def mark_justified(self, transaction_ids: Collection[int]) -> int:
        return self._expenses.classify(transaction_ids, justification=Justification.JUSTIFIED)

    def analyse(self, period: DateRange) -> WasteReport:
        """Confirmed and suspected waste among the expenses of ``period``."""
        with self._factory() as session:
            repo = FinanceRepository(session)
            # Whole months, because several rules compare one month with the ones before.
            first = add_months(period.start.replace(day=1), -BASELINE_MONTHS)
            history = repo.spending(DateRange(first, month_range(period.end).end))
            income = repo.earned_income(period)
            frequencies = {
                row.id: row.frequency
                for row in CommitmentRepository(session).outgoings()
                if row.is_active
            }
            buckets = BudgetRepository(session).envelope_buckets()
            months = sorted({_month(row) for row in history if row.transaction_date in period})
            budgets = [month_budget(session, month) for month in months]

            found = _Detector(history, months, self._limits)
            found.run(budgets, buckets)

            rows = [row for row in history if row.transaction_date in period]
            items = [item for row in rows if (item := _to_item(row, found.flags.get(row.id)))]
            avoidable = _avoidable_monthly(rows, items, found.series, frequencies)
        spent = sum(row.amount_minor for row in rows)
        confirmed = sum(item.wasted_minor for item in items if item.is_confirmed)
        suspected = sum(item.wasted_minor for item in items if not item.is_confirmed)
        items.sort(key=lambda i: (not i.is_confirmed, -i.wasted_minor, i.transaction_date))
        return WasteReport(
            items=items,
            expenditure_minor=spent,
            income_minor=income,
            confirmed_minor=confirmed,
            suspected_minor=suspected,
            confirmed_of_expenses=percent_of(confirmed, spent),
            confirmed_of_income=percent_of(confirmed, income),
            suspected_of_expenses=percent_of(suspected, spent),
            suspected_of_income=percent_of(suspected, income),
            avoidable_monthly_minor=avoidable,
            projected_annual_minor=avoidable * 12,
            top=_top(items),
        )


def _name(row: FinanceTransaction) -> str:
    return (row.merchant or row.title).strip()


def _key(row: FinanceTransaction) -> str:
    return _name(row).casefold()


def _is_essential(row: FinanceTransaction) -> bool:
    return row.necessity is Necessity.ESSENTIAL or row.essential_need_id is not None


def _month(row: FinanceTransaction) -> date:
    return row.transaction_date.replace(day=1)


class _Detector:
    """Applies every rule. ``flags`` maps a transaction id to why it is suspected."""

    def __init__(
        self,
        history: Sequence[FinanceTransaction],
        months: Sequence[date],
        limits: WasteLimits,
    ) -> None:
        self._history = history
        self._months = months
        self._limits = limits
        self.flags: dict[int, list[WasteFlag]] = {}
        self._by_month: defaultdict[date, list[FinanceTransaction]] = defaultdict(list)
        for row in history:
            self._by_month[_month(row)].append(row)
        # Transactions of each repeating charge, oldest first.
        self.series = self._find_series()

    def run(self, budgets: Iterable[MonthBudget], buckets: dict[int, BudgetBucket]) -> None:
        self._unused_recurring()
        self._impulse_tags()
        self._fees()
        self._duplicates()
        for month in self._months:
            self._repeated_small(self._by_month[month])
            self._spikes(month)
        for budget in budgets:
            self._overshoot(budget, buckets)

    def _flag(self, row: FinanceTransaction, rule: WasteRule, amount: int, reason: str) -> None:
        if row.justification is Justification.NEEDS_REVIEW and amount > 0:
            self.flags.setdefault(row.id, []).append(
                WasteFlag(rule=rule, amount_minor=min(amount, row.amount_minor), reason=reason)
            )

    def _flag_excess(
        self, rows: Iterable[FinanceTransaction], excess: int, rule: WasteRule, reason: str
    ) -> None:
        """Spread an excess over ``rows`` in order until it is used up."""
        for row in rows:
            if excess <= 0:
                return
            self._flag(row, rule, min(excess, row.amount_minor), reason)
            excess -= row.amount_minor

    def _find_series(self) -> dict[str, list[FinanceTransaction]]:
        linked: defaultdict[str, list[FinanceTransaction]] = defaultdict(list)
        alike: defaultdict[tuple[str, int], list[FinanceTransaction]] = defaultdict(list)
        for row in self._history:
            if row.recurring_id is not None:
                linked[f"#{row.recurring_id}"].append(row)
            else:
                alike[_key(row), row.amount_minor].append(row)
        for (name, amount), rows in alike.items():
            months = {_month(row) for row in rows}
            # The same charge once a month, three months in a row.
            in_a_row = any(
                {add_months(month, step) for step in range(BASELINE_MONTHS)} <= months
                for month in months
            )
            if in_a_row and len(rows) == len(months):
                linked[f"{name}|{amount}"] = rows
        return linked

    def _unused_recurring(self) -> None:
        """The app cannot see usage, so it asks about repeats nobody vouched for."""
        for rows in self.series.values():
            judged = [r for r in rows if r.justification is not Justification.NEEDS_REVIEW]
            if judged and judged[-1].justification is Justification.JUSTIFIED:
                continue
            for row in rows:
                if not _is_essential(row):
                    self._flag(
                        row,
                        WasteRule.UNUSED_RECURRING,
                        row.amount_minor,
                        "Repeats, and you have not confirmed you still use it",
                    )

    def _impulse_tags(self) -> None:
        for row in self._history:
            if any(tag.name.casefold().startswith(IMPULSE_TAG) for tag in row.tags):
                self._flag(row, WasteRule.IMPULSE_TAG, row.amount_minor, "Tagged as an impulse buy")

    def _fees(self) -> None:
        for row in self._history:
            category = row.category.name.casefold() if row.category else ""
            text = f"{row.title} | {row.merchant or ''}"
            if category == _FEE_CATEGORY or _FEE.search(text):
                self._flag(
                    row, WasteRule.CONVENIENCE_FEE, row.amount_minor, "A fee or extra charge"
                )

    def _duplicates(self) -> None:
        """Every repeat after the first is suspected, never the first itself."""
        window = timedelta(days=self._limits.duplicate_days)
        latest: dict[tuple[str, int], date] = {}
        for row in self._history:
            key = (_key(row), row.amount_minor)
            before = latest.get(key)
            if before is not None and row.transaction_date - before <= window:
                self._flag(
                    row,
                    WasteRule.DUPLICATE,
                    row.amount_minor,
                    f"Same amount and payee as on {before.day} {before:%b}",
                )
            latest[key] = row.transaction_date

    def _repeated_small(self, rows: Iterable[FinanceTransaction]) -> None:
        groups: defaultdict[str, list[FinanceTransaction]] = defaultdict(list)
        for row in rows:
            small = row.amount_minor <= self._limits.small_amount_minor
            if small and not _is_essential(row):
                groups[_key(row)].append(row)
        for group in groups.values():
            if len(group) >= self._limits.small_count:
                reason = f"{len(group)} small spends in the month"
                for row in group:
                    self._flag(row, WasteRule.REPEATED_SMALL, row.amount_minor, reason)

    def _spikes(self, month: date) -> None:
        """Compare each category with its average over the three months before."""

        def by_category(rows: Iterable[FinanceTransaction]) -> dict[int, int]:
            totals: defaultdict[int, int] = defaultdict(int)
            for row in rows:
                if row.category_id is not None:
                    totals[row.category_id] += row.amount_minor
            return totals

        earlier = [
            by_category(self._by_month.get(add_months(month, -back), []))
            for back in range(1, BASELINE_MONTHS + 1)
        ]
        for category_id, spent in by_category(self._by_month[month]).items():
            history = [totals.get(category_id, 0) for totals in earlier]
            if not all(history):
                continue  # No steady baseline, such as a yearly premium.
            average = sum(history) // BASELINE_MONTHS
            excess = spent - average
            if (
                spent * 100 <= average * self._limits.spike_percent
                or excess < self._limits.spike_minimum_minor
            ):
                continue
            rows = [r for r in self._by_month[month] if r.category_id == category_id]
            rows.sort(key=lambda r: -r.amount_minor)
            reason = (
                f"{rows[0].category.name if rows[0].category else 'Category'} is "
                f"{format_inr(excess)} above its 3-month average"
            )
            self._flag_excess(rows, excess, WasteRule.SPENDING_SPIKE, reason)

    def _overshoot(self, budget: MonthBudget, buckets: dict[int, BudgetBucket]) -> None:
        """Point at the latest optional spending in a slice that went over."""
        if budget.income_minor <= 0:
            return
        for line in budget.lines:
            if line.bucket is BudgetBucket.SAVINGS or line.actual_minor is None:
                continue
            excess = line.actual_minor - line.allocated_minor
            rows = [
                row
                for row in reversed(self._by_month[budget.month])
                if not _is_essential(row)
                and (
                    buckets.get(row.envelope_id or 0) is line.bucket
                    if line.bucket
                    else row.category_id in line.category_ids
                )
            ]
            reason = f"“{line.name}” is {format_inr(max(0, excess))} over budget"
            self._flag_excess(rows, excess, WasteRule.BUDGET_OVERSHOOT, reason)


def _to_item(row: FinanceTransaction, flags: Sequence[WasteFlag] | None) -> WasteItem | None:
    confirmed = row.justification is Justification.UNWANTED
    if not confirmed and not flags:
        return None
    return WasteItem(
        transaction_id=row.id,
        transaction_date=row.transaction_date,
        title=row.title,
        merchant=row.merchant,
        category_name=row.category.name if row.category else None,
        amount_minor=row.amount_minor,
        # Several rules can point at the same rupees, so they are not added up.
        wasted_minor=(
            row.amount_minor if confirmed else max(flag.amount_minor for flag in flags or ())
        ),
        is_confirmed=confirmed,
        flags=() if confirmed else tuple(flags or ()),
    )


def _avoidable_monthly(
    rows: Iterable[FinanceTransaction],
    items: Iterable[WasteItem],
    series: dict[str, list[FinanceTransaction]],
    frequencies: dict[int, Frequency],
) -> int:
    """The monthly cost of repeating charges that are confirmed or suspected waste."""
    wasted = {
        item.transaction_id
        for item in items
        if item.is_confirmed or any(f.rule is WasteRule.UNUSED_RECURRING for f in item.flags)
    }
    in_period = {row.id for row in rows}
    total = 0
    for charges in series.values():
        current = [row for row in charges if row.id in in_period]
        if not current or current[-1].id not in wasted:
            continue
        latest = current[-1]
        if latest.recurring_id is None:
            total += latest.amount_minor
        elif latest.recurring_id in frequencies:  # Otherwise it was already stopped.
            total += monthly_equivalent(latest.amount_minor, frequencies[latest.recurring_id])
    return total


def _top(items: Iterable[WasteItem]) -> list[AvoidableExpense]:
    groups: defaultdict[tuple[str, bool], list[WasteItem]] = defaultdict(list)
    for item in items:
        name = (item.merchant or item.title).strip().casefold()
        groups[name, item.is_confirmed].append(item)
    found = [
        AvoidableExpense(
            name=(group[0].merchant or group[0].title).strip(),
            amount_minor=sum(item.wasted_minor for item in group),
            count=len(group),
            is_confirmed=confirmed,
        )
        for (_name, confirmed), group in groups.items()
    ]
    found.sort(key=lambda entry: (-entry.amount_minor, entry.name.casefold()))
    return found[:TOP_COUNT]
