"""The tables of each report, independent of the file format.

Excel, PDF and CSV all draw these, so a figure cannot differ between them. Money stays in
paise here, and each format turns it into rupees.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from enum import StrEnum
from typing import Any

from app import labels
from app.core.constants import (
    BudgetBucket,
    Justification,
    MetricDataType,
    MetricKey,
    Necessity,
)
from app.core.date_utils import DateRange
from app.core.money_utils import percent_of
from app.schemas.comparison import Change, Figure
from app.schemas.finance import AccountBalance, EnvelopeBalance, TransactionRead
from app.schemas.health import HealthEntryRead, HealthSummary, MetricRead
from app.schemas.planning import AnalysisRow
from app.schemas.reports import Check, FinanceReport, HealthReport, ReportOptions


class Kind(StrEnum):
    TEXT = "text"
    DATE = "date"
    MONTH = "month"
    MONEY = "money"
    PERCENT = "percent"
    NUMBER = "number"
    COUNT = "count"


@dataclass(frozen=True, slots=True)
class Column[R]:
    header: str
    kind: Kind
    get: Callable[[R], Any]
    width: int = 14
    is_sensitive: bool = False
    is_note: bool = False


@dataclass(frozen=True, slots=True)
class Table:
    title: str
    headers: tuple[str, ...]
    kinds: tuple[Kind, ...]
    widths: tuple[int, ...]
    rows: list[tuple[Any, ...]]
    total: tuple[Any, ...] | None = None
    empty_text: str = "Nothing in this period"
    note: str = ""


@dataclass(frozen=True, slots=True)
class Sheet:
    name: str
    tables: list[Table] = field(default_factory=list)


def make_table[R](
    title: str,
    columns: Sequence[Column[R]],
    records: Iterable[R],
    options: ReportOptions,
    *,
    totals: dict[str, Any] | None = None,
    empty_text: str = "Nothing in this period",
    note: str = "",
) -> Table:
    """Leave out the columns the options exclude. ``totals`` is by column heading."""
    shown = [
        column
        for column in columns
        if not (column.is_sensitive and options.hide_sensitive)
        and not (column.is_note and not options.include_notes)
    ]
    rows = [tuple(column.get(record) for column in shown) for record in records]
    total = None
    if totals is not None and rows:
        total = ("Total", *(totals.get(column.header, "") for column in shown[1:]))
    return Table(
        title=title,
        headers=tuple(column.header for column in shown),
        kinds=tuple(column.kind for column in shown),
        widths=tuple(column.width for column in shown),
        rows=rows,
        total=total,
        empty_text=empty_text,
        note=note,
    )


# --- Shared ---------------------------------------------------------------------------


def _pairs(title: str, rows: list[tuple[Any, ...]], *headers: str, kinds: Sequence[Kind]) -> Table:
    widths = (38, *([18] * (len(headers) - 1)))
    return Table(title, headers, tuple(kinds), widths, rows)


def checks_table(checks: Sequence[Check]) -> Table:
    """One table for money or for health figures. A report never mixes the two."""
    kind = Kind.MONEY if checks and checks[0].is_money else Kind.NUMBER
    return Table(
        "Checked against the dashboard",
        ("Total", "Dashboard", "Rows in this report", "Result"),
        (Kind.TEXT, kind, kind, Kind.TEXT),
        (38, 18, 18, 18),
        [(c.name, c.dashboard, c.rows, "Agrees" if c.agrees else "Differs") for c in checks],
    )


def period_text(period: DateRange) -> str:
    start = labels.format_date(period.start)
    return start if period.days == 1 else f"{start} to {labels.format_date(period.end)}"


# --- Finance --------------------------------------------------------------------------

_T = TransactionRead
_DATE: Column[_T] = Column("Date", Kind.DATE, lambda r: r.transaction_date, 13)
_TITLE: Column[_T] = Column("Description", Kind.TEXT, lambda r: r.title, 32)
_PAYEE: Column[_T] = Column("Payee", Kind.TEXT, lambda r: r.merchant or "", 20, is_sensitive=True)
_CATEGORY: Column[_T] = Column(
    "Category", Kind.TEXT, lambda r: r.category_name or "No category", 20
)
_PLACE: Column[_T] = Column("Account", Kind.TEXT, labels.place, 30, is_sensitive=True)
_AMOUNT: Column[_T] = Column("Amount", Kind.MONEY, lambda r: r.amount_minor, 18)
_NOTES: Column[_T] = Column("Notes", Kind.TEXT, lambda r: r.notes or "", 36, is_note=True)
_RECEIVED = (_DATE, _TITLE, _CATEGORY, _PLACE, _AMOUNT, _NOTES)
_SPENT: tuple[Column[_T], ...] = (
    _DATE,
    _TITLE,
    _PAYEE,
    _CATEGORY,
    Column("Necessity", Kind.TEXT, lambda r: labels.NECESSITY[r.necessity], 15),
    Column("Review", Kind.TEXT, lambda r: labels.JUSTIFICATION[r.justification], 15),
    _PLACE,
    Column(
        "Paid by",
        Kind.TEXT,
        lambda r: labels.PAYMENT_METHOD[r.payment_method] if r.payment_method else "",
        14,
        is_sensitive=True,
    ),
    _AMOUNT,
    _NOTES,
)


def transactions_table(
    title: str,
    rows: Sequence[TransactionRead],
    options: ReportOptions,
    *,
    columns: Sequence[Column[TransactionRead]] = _SPENT,
    empty_text: str,
    note: str = "",
) -> Table:
    return make_table(
        title,
        columns,
        rows,
        options,
        totals={"Amount": sum(row.amount_minor for row in rows)},
        empty_text=empty_text,
        note=note,
    )


def finance_figures(report: FinanceReport) -> Table:
    s = report.data.summary

    def share(amount: int) -> Decimal | None:
        return percent_of(amount, s.income_minor)

    # A blank share has no meaning, unlike N/A, which means that there was no income.
    rows: list[tuple[Any, ...]] = [
        ("Income", s.income_minor, ""),
        ("Expenditure", s.expenditure_minor, share(s.expenditure_minor)),
        ("Savings", s.savings_minor, s.savings_rate),
        ("Essential spending", s.essential_minor, share(s.essential_minor)),
        ("Non-essential spending", s.non_essential_minor, share(s.non_essential_minor)),
        ("Unclassified spending", s.unclassified_minor, share(s.unclassified_minor)),
        ("Unwanted spending", s.unwanted_minor, share(s.unwanted_minor)),
        ("Refunds and other credits (not income)", s.refunds_minor, ""),
    ]
    if not report.options.hide_sensitive:
        rows += [
            ("Total balance in 3 accounts", s.total_balance_minor, ""),
            ("Available balance", s.available_balance_minor, ""),
        ]
    return _pairs(
        "Key figures",
        rows,
        "Figure",
        "Amount",
        "Share of income",
        kinds=(Kind.TEXT, Kind.MONEY, Kind.PERCENT),
    )


def income_table(report: FinanceReport) -> Table:
    i = report.data.income
    return _pairs(
        "Where money came from",
        [
            ("Salary", i.salary_minor),
            ("Bonus", i.bonus_minor),
            ("Other income", i.other_minor),
            ("Refunds (not income)", i.refunds_minor),
            ("Reimbursements (not income)", i.reimbursements_minor),
            ("Allowances (not income)", i.allowances_minor),
        ],
        "Kind",
        "Amount",
        kinds=(Kind.TEXT, Kind.MONEY),
    )


def balances_table(report: FinanceReport) -> Table:
    records: list[tuple[str, AccountBalance | EnvelopeBalance]] = []
    for account in report.data.balances.accounts:
        records.append((account.name, account))
        records += [(f"    {part.name}", part) for part in account.envelopes]
    columns: list[Column[tuple[str, AccountBalance | EnvelopeBalance]]] = [
        Column("Account", Kind.TEXT, lambda r: r[0], 38),
        Column("Opening", Kind.MONEY, lambda r: r[1].opening_minor, 18),
        Column("Credit", Kind.MONEY, lambda r: r[1].credit_minor, 18),
        Column("Debit", Kind.MONEY, lambda r: r[1].debit_minor, 18),
        Column("Total money spend", Kind.MONEY, lambda r: r[1].spend_minor, 18),
        Column("Closing", Kind.MONEY, lambda r: r[1].closing_minor, 18),
    ]
    return make_table("Account balances", columns, records, report.options)


def budget_table(report: FinanceReport) -> Table:
    records = [(budget, line) for budget in report.budgets for line in budget.lines]
    return make_table(
        "Budget by month",
        [
            Column("Month", Kind.MONTH, lambda r: r[0].month, 13),
            Column("Share", Kind.TEXT, lambda r: r[1].name, 24),
            Column("Percent", Kind.PERCENT, lambda r: Decimal(r[1].percent_bp) / 100, 11),
            Column("Allocated", Kind.MONEY, lambda r: r[1].allocated_minor, 18),
            Column("Actual", Kind.MONEY, lambda r: r[1].actual_minor, 18),
            Column("Remaining", Kind.MONEY, lambda r: r[1].remaining_minor, 18),
            Column("Used", Kind.PERCENT, lambda r: r[1].used_percent, 11),
            Column(
                "Status",
                Kind.TEXT,
                lambda r: labels.BUDGET_STATUS[r[1].status] if r[1].status else "",
                16,
            ),
        ],
        records,
        report.options,
        empty_text="No month in this period has started",
        note="Whole months. N/A means the share is not tracked.",
    )


def analysis_table(report: FinanceReport) -> Table:
    *months, total = report.analysis
    columns: list[Column[AnalysisRow]] = [
        Column("Month", Kind.MONTH, lambda r: r.month, 13),
        Column("Income", Kind.MONEY, lambda r: r.income_minor, 18),
        Column("Needs", Kind.MONEY, lambda r: r.needs_minor, 18),
        Column("Needs %", Kind.PERCENT, lambda r: r.needs_percent, 11),
        Column("Wants", Kind.MONEY, lambda r: r.wants_minor, 18),
        Column("Wants %", Kind.PERCENT, lambda r: r.wants_percent, 11),
        Column("Savings", Kind.MONEY, lambda r: r.savings_minor, 18),
        Column("Savings %", Kind.PERCENT, lambda r: r.savings_percent, 11),
    ]
    target = ", ".join(
        f"{bucket.value} {labels.format_bp(report.target_bp[bucket])}" for bucket in BudgetBucket
    )
    return make_table(
        "50/30/20 analysis",
        columns,
        months,
        report.options,
        totals={column.header: column.get(total) for column in columns[1:]},
        note=f"Target: {target}. Whole months. Savings is income less needs and wants.",
    )


def category_table(report: FinanceReport) -> Table:
    counts: dict[int | None, int] = {}
    for row in report.expenses:
        counts[row.category_id] = counts.get(row.category_id, 0) + 1
    return make_table(
        "Spending by category",
        [
            Column("Category", Kind.TEXT, lambda c: c.name, 28),
            Column("Entries", Kind.COUNT, lambda c: counts.get(c.category_id, 0), 11),
            Column("Amount", Kind.MONEY, lambda c: c.amount_minor, 18),
            Column("Share", Kind.PERCENT, lambda c: c.share, 11),
        ],
        report.data.categories,
        report.options,
        totals={
            "Entries": len(report.expenses),
            "Amount": sum(c.amount_minor for c in report.data.categories),
        },
        empty_text="No spending in this period",
    )


def _change_columns(name: str) -> list[Column[Change]]:
    known = set(Figure)
    return [
        Column(
            name,
            Kind.TEXT,
            lambda c: labels.FIGURE[Figure(c.name)] if c.name in known else c.name,
            28,
        ),
        Column("This period", Kind.MONEY, lambda c: c.current_minor, 18),
        Column("Period before", Kind.MONEY, lambda c: c.previous_minor, 18),
        Column("Change", Kind.MONEY, lambda c: c.change_minor, 18),
        Column("% change", Kind.PERCENT, lambda c: c.change_percent, 11),
    ]


def comparison_tables(report: FinanceReport) -> list[Table]:
    c = report.comparison
    before = period_text(DateRange(c.previous_start, c.previous_end))
    return [
        make_table(
            "Month by month",
            [
                Column("Month", Kind.MONTH, lambda m: m.month, 28),
                Column("Income", Kind.MONEY, lambda m: m.income_minor, 18),
                Column("Expenses", Kind.MONEY, lambda m: m.expenditure_minor, 18),
                Column("Savings", Kind.MONEY, lambda m: m.savings_minor, 18),
                Column("Expenses % change", Kind.PERCENT, lambda m: m.expenditure_change, 11),
            ],
            report.months,
            report.options,
            note="Whole months.",
        ),
        make_table(
            "Compared with the period before",
            _change_columns("Figure"),
            c.figures,
            report.options,
            note=f"The period before is {before}.",
        ),
        make_table(
            "Categories compared", _change_columns("Category"), c.categories, report.options
        ),
    ]


def finance_sheets(report: FinanceReport) -> list[Sheet]:
    """Every sheet of the workbook but the charts."""
    options, expenses = report.options, report.expenses
    summary = [finance_figures(report), income_table(report)]
    if not options.hide_sensitive:
        summary.append(balances_table(report))
    summary.append(checks_table(report.checks))

    def spending(title: str, rows: list[TransactionRead], empty: str) -> list[Table]:
        return [transactions_table(title, rows, options, empty_text=empty)]

    return [
        Sheet("Summary", summary),
        Sheet(
            "Income",
            [
                transactions_table(
                    "Income",
                    report.income,
                    options,
                    columns=_RECEIVED,
                    empty_text="No income in this period",
                ),
                transactions_table(
                    "Refunds and other credits",
                    report.credits,
                    options,
                    columns=_RECEIVED,
                    empty_text="None in this period",
                    note="Never counted as income.",
                ),
            ],
        ),
        Sheet("Expenses", spending("Expenses", expenses, "No expenses in this period")),
        Sheet(
            "Essential_Expenses",
            spending(
                "Essential expenses",
                [r for r in expenses if r.necessity is Necessity.ESSENTIAL],
                "No essential expenses in this period",
            ),
        ),
        Sheet(
            "NonEssential_Expenses",
            spending(
                "Non-essential expenses",
                [r for r in expenses if r.necessity is Necessity.NON_ESSENTIAL],
                "No non-essential expenses in this period",
            ),
        ),
        Sheet(
            "Unwanted_Expenses",
            spending(
                "Unwanted expenses",
                [r for r in expenses if r.justification is Justification.UNWANTED],
                "No expenses marked unwanted in this period",
            ),
        ),
        Sheet("Budget_Allocation", [budget_table(report)]),
        Sheet("50_30_20_Analysis", [analysis_table(report)]),
        Sheet("Category_Analysis", [category_table(report)]),
        Sheet("Monthly_Comparison", comparison_tables(report)),
    ]


# --- Health ---------------------------------------------------------------------------

SENSITIVE_METRICS = frozenset(
    {MetricKey.WEIGHT, MetricKey.CALORIES, MetricKey.MOOD, MetricKey.STRESS}
)
_SLEEP_KEYS = frozenset({MetricKey.SLEEP, MetricKey.SLEEP_QUALITY})
_ACTIVITY_KEYS = frozenset({MetricKey.STEPS, MetricKey.WORKOUT_TYPE, MetricKey.WORKOUT_MIN})
_KINDS = {
    MetricDataType.DECIMAL: Kind.NUMBER,
    MetricDataType.INTEGER: Kind.COUNT,
    MetricDataType.RATING: Kind.COUNT,
}
_E = HealthEntryRead
_DAY: Column[_E] = Column("Date", Kind.DATE, lambda e: e.entry_date, 13)
_DAY_NOTES: Column[_E] = Column("Notes", Kind.TEXT, lambda e: e.notes or "", 40, is_note=True)


def _metric_column(metric: MetricRead) -> Column[HealthEntryRead]:
    def value(entry: HealthEntryRead) -> Any:
        found = entry.values.get(metric.metric_key)
        if isinstance(found, bool):
            return "Yes" if found else "No"
        if isinstance(found, float):
            return Decimal(str(found))
        return "" if found is None else found

    return Column(
        labels.metric_title(metric),
        _KINDS.get(metric.data_type, Kind.TEXT),
        value,
        max(13, len(labels.metric_title(metric)) + 3),
        is_sensitive=metric.metric_key in SENSITIVE_METRICS,
    )


def _time(value: Any) -> str:
    return "" if value is None else f"{value:%H:%M}"


def _summary_rows(s: HealthSummary, *, hide_sensitive: bool) -> list[tuple[str, Any]]:
    rows = [
        (MetricKey.WEIGHT, "Average Weight (kg)", s.average_weight_kg),
        (MetricKey.SLEEP, "Average Sleep (hrs)", s.average_sleep_hrs),
        (MetricKey.STEPS, "Total Steps", s.total_steps),
        (MetricKey.STEPS, "Average Daily Steps", s.average_daily_steps),
        (
            MetricKey.STEPS,
            f"Days with {labels.format_number(s.steps_target)}+ Steps",
            s.days_at_steps_target,
        ),
        (MetricKey.WATER, "Average Water (L)", s.average_water_l),
        (MetricKey.WORKOUT_MIN, "Total Workout (min)", s.total_workout_min),
        (MetricKey.CALORIES, "Average Calories Intake", s.average_calories_intake),
        (MetricKey.MOOD, "Average Mood (1-5)", s.average_mood),
    ]
    return [
        (name, value)
        for key, name, value in rows
        if not (hide_sensitive and key in SENSITIVE_METRICS)
    ]


def health_figures(report: HealthReport) -> Table:
    rows = _summary_rows(report.summary, hide_sensitive=report.options.hide_sensitive)
    rows += [
        ("Days logged", report.summary.days_logged),
        ("Days missing", len(report.summary.missing_days)),
    ]
    return _pairs("Key figures", rows, "Figure", "Value", kinds=(Kind.TEXT, Kind.NUMBER))


def daily_table(report: HealthReport) -> Table:
    columns = [_DAY, *(_metric_column(m) for m in report.metrics), _DAY_NOTES]
    return make_table(
        "Daily records",
        columns,
        report.entries,
        report.options,
        empty_text="Nothing logged in this period",
        note="Blank means it was not logged.",
    )


def _averages(report: HealthReport, key: str) -> Column[HealthEntryRead]:
    by_day = {point.day: point.average_7 for point in report.trends.get(key, ())}
    return Column("7-day average", Kind.NUMBER, lambda e: by_day.get(e.entry_date), 15)


def _subset(
    report: HealthReport, title: str, columns: Sequence[Column[HealthEntryRead]], keys: frozenset
) -> Table:
    logged = [entry for entry in report.entries if keys & entry.values.keys()]
    return make_table(
        title, columns, logged, report.options, empty_text="Nothing logged in this period"
    )


def goals_table(report: HealthReport) -> Table:
    shown = [
        goal
        for goal in report.goals
        if not (report.options.hide_sensitive and goal.metric.metric_key in SENSITIVE_METRICS)
    ]
    return make_table(
        "Health goals",
        [
            Column("Goal", Kind.TEXT, lambda g: g.name, 30),
            Column("Metric", Kind.TEXT, lambda g: g.metric.display_name, 22),
            Column(
                "Target",
                Kind.TEXT,
                lambda g: labels.goal_target(
                    g.goal_type, g.target_min, g.target_max, g.metric.unit
                ),
                28,
            ),
            Column("How often", Kind.TEXT, lambda g: labels.GOAL_PERIOD[g.period], 15),
            Column("Met", Kind.COUNT, lambda g: g.met_count, 9),
            Column("Counted", Kind.COUNT, lambda g: g.counted, 10),
            Column("Success", Kind.PERCENT, lambda g: g.success_percent, 11),
            Column("Current streak", Kind.COUNT, lambda g: g.streak.current, 15),
        ],
        shown,
        report.options,
        empty_text="No health goals yet",
        note="Since each goal started, not only in this period.",
    )


def habits_table(report: HealthReport) -> Table:
    return make_table(
        "Habits",
        [
            Column("Habit", Kind.TEXT, lambda h: h.name, 30),
            Column("How often", Kind.TEXT, lambda h: labels.GOAL_PERIOD[h.period], 15),
            Column("Kept", Kind.COUNT, lambda h: h.achieved, 10),
            Column("Counted", Kind.COUNT, lambda h: h.counted, 10),
            Column("Consistency", Kind.PERCENT, lambda h: h.percent, 13),
        ],
        report.habits,
        report.options,
        empty_text="No active habits",
        note="Finished days, weeks or months in this period that reached the target.",
    )


def health_months_table(report: HealthReport) -> Table:
    hide = report.options.hide_sensitive
    names = [name for name, _ in _summary_rows(report.summary, hide_sensitive=hide)]
    rows = [
        (
            item.month,
            *(value for _, value in _summary_rows(item.summary, hide_sensitive=hide)),
            item.summary.days_logged,
        )
        for item in report.months
    ]
    return Table(
        "Month by month",
        ("Month", *names, "Days logged"),
        (Kind.MONTH, *([Kind.NUMBER] * len(names)), Kind.COUNT),
        (13, *(max(14, len(name) + 2) for name in names), 13),
        rows,
        note="Whole months.",
    )


def health_sheets(report: HealthReport) -> list[Sheet]:
    columns = {metric.metric_key: _metric_column(metric) for metric in report.metrics}

    def pick(keys: Iterable[str]) -> list[Column[HealthEntryRead]]:
        return [column for key, column in columns.items() if key in keys]

    target = report.summary.steps_target
    steps: list[Column[HealthEntryRead]] = []
    if MetricKey.STEPS in columns:
        steps = [
            Column(
                f"{labels.format_number(target)}+ steps",
                Kind.TEXT,
                lambda e: (
                    ""
                    if MetricKey.STEPS not in e.values
                    else "Yes"
                    if e.values[MetricKey.STEPS] >= target
                    else "No"
                ),
                14,
            )
        ]
    lifestyle = frozenset(columns) - _SLEEP_KEYS - _ACTIVITY_KEYS - {MetricKey.WATER}
    sleep_times: list[Column[HealthEntryRead]] = [
        Column("Asleep", Kind.TEXT, lambda e: _time(e.sleep_start), 10),
        Column("Awake", Kind.TEXT, lambda e: _time(e.wake_time), 10),
    ]
    return [
        Sheet("Summary", [health_figures(report), checks_table(report.checks)]),
        Sheet("Daily_Records", [daily_table(report)]),
        Sheet(
            "Sleep",
            [
                _subset(
                    report,
                    "Sleep",
                    [
                        _DAY,
                        *sleep_times,
                        *pick(_SLEEP_KEYS),
                        _averages(report, MetricKey.SLEEP),
                    ],
                    _SLEEP_KEYS,
                )
            ],
        ),
        Sheet(
            "Hydration",
            [
                _subset(
                    report,
                    "Water",
                    [_DAY, *pick({MetricKey.WATER}), _averages(report, MetricKey.WATER)],
                    frozenset({MetricKey.WATER}),
                )
            ],
        ),
        Sheet(
            "Physical_Activity",
            [
                _subset(
                    report,
                    "Physical activity",
                    [
                        _DAY,
                        *pick(_ACTIVITY_KEYS),
                        *steps,
                    ],
                    _ACTIVITY_KEYS,
                )
            ],
        ),
        Sheet(
            "Lifestyle",
            [_subset(report, "Lifestyle", [_DAY, *pick(lifestyle)], lifestyle)],
        ),
        Sheet("Goals", [goals_table(report)]),
        Sheet("Habit_Analysis", [habits_table(report)]),
        Sheet("Monthly_Comparison", [health_months_table(report)]),
    ]
