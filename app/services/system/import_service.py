"""Imports the user's datasheets, and any other CSV or Excel table.

Every import is previewed first: nothing is saved until :meth:`ImportService.commit`, which
saves all new rows in one database transaction or none of them.
"""

from __future__ import annotations

import logging
import math
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from datetime import date, datetime, time
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app import labels
from app.core.constants import (
    CATEGORY_TYPE_FOR,
    MOVEMENT_TYPES,
    SPENDING_TYPES,
    AccountType,
    ImportKind,
    Justification,
    MetricDataType,
    MetricKey,
    Necessity,
    PaymentMethod,
    RowState,
    SystemCategory,
    TransactionType,
)
from app.core.date_utils import parse_time
from app.core.exceptions import ImportFileError, PersonalPulseError, ValidationError
from app.core.money_utils import format_inr
from app.database.session import session_scope
from app.models import FinanceTransaction
from app.repositories.finance_repository import FinanceRepository
from app.repositories.health_repository import HealthRepository
from app.schemas.common import Schema, validated
from app.schemas.finance import AccountRead, CategoryRead, OpeningBalance, TransactionInput
from app.schemas.health import HealthEntryInput, MetricRead
from app.schemas.imports import (
    FileLayout,
    ImportField,
    ImportPreview,
    ImportRequest,
    ImportResult,
    ImportRow,
    SheetCheck,
    SheetLayout,
)
from app.services.finance.transaction_service import (
    apply_opening_balances,
    check_references,
    insert_transaction,
)
from app.services.health.entry_service import insert_entry
from app.services.health.values import average_of, clean_value, metric_read, total_of
from app.services.reports.csv_exporter import write_csv
from app.services.reports.files import csv_text, save_whole
from app.services.system.datasheets import (
    NO_DESCRIPTION,
    Draft,
    Place,
    Places,
    category_for,
    credit_kind,
    has_finance_sheets,
    is_card_bill,
    is_cash_withdrawal,
    read_finance,
)
from app.services.system.import_files import (
    Grid,
    find_header,
    is_number,
    read_amount,
    read_date,
    read_grids,
    read_number,
    shown,
    words,
)

logger = logging.getLogger(__name__)
type Progress = Callable[[int, str], None]
type Key = tuple[Any, ...]

FINANCE_FIELDS = (
    ImportField(key="date", label="Date", is_required=True),
    ImportField(key="description", label="Description"),
    ImportField(key="amount", label="Amount"),
    ImportField(key="debit", label="Money out (debit)"),
    ImportField(key="credit", label="Money in (credit)"),
    ImportField(key="type", label="Type"),
    ImportField(key="category", label="Category"),
    ImportField(key="payee", label="Payee"),
    ImportField(key="account", label="Account"),
    ImportField(key="envelope", label="Envelope"),
    ImportField(key="to_account", label="To account"),
    ImportField(key="to_envelope", label="To envelope"),
    ImportField(key="necessity", label="Necessity"),
    ImportField(key="review", label="Review"),
    ImportField(key="payment_method", label="Payment method"),
    ImportField(key="tags", label="Tags"),
    ImportField(key="notes", label="Notes"),
)
# Other headings that mean the same. The labels above and the keys count too.
_OTHER_NAMES = {
    "date": ("transaction date", "txn date", "value date", "day", "entry date"),
    "description": ("title", "narration", "particulars", "details", "remarks", "item"),
    "amount": ("amount inr", "value", "amount rs"),
    "debit": ("debit", "withdrawal", "withdrawals", "withdrawal amt", "spent", "paid out"),
    "credit": ("credit", "deposit", "deposits", "deposit amt", "received", "paid in"),
    "type": ("transaction type", "kind"),
    "payee": ("merchant", "paid to", "vendor"),
    "payment_method": ("payment mode", "mode", "paid by"),
    "review": ("justification",),
    "notes": ("note", "comment", "comments"),
}
_HEALTH_EXTRAS = (
    ImportField(key="asleep", label="Time asleep"),
    ImportField(key="awake", label="Time awake"),
    ImportField(key="notes", label="Notes"),
)
_TYPE_WORDS = {
    "debit": TransactionType.EXPENSE,
    "dr": TransactionType.EXPENSE,
    "withdrawal": TransactionType.EXPENSE,
    "spending": TransactionType.EXPENSE,
    "refund": TransactionType.REFUND,
    "credit card spend": TransactionType.CREDIT_CARD_SPEND,
    "card settlement": TransactionType.CARD_SETTLEMENT,
}
_STEP = 50


def _nothing(_percent: int, _step: str) -> None:
    """For callers that do not show progress."""


class ImportService:
    def __init__(self, factory: sessionmaker[Session]) -> None:
        self._factory = factory

    # --- Before the preview -----------------------------------------------------------

    def fields(self, kind: ImportKind) -> list[ImportField]:
        """What the columns of a plain table can be mapped to."""
        if kind in (ImportKind.FINANCE_TABLE, ImportKind.FINANCE_DATASHEET):
            return list(FINANCE_FIELDS)
        with self._factory() as session:
            return _health_fields(_metrics(session))

    def accounts(self) -> list[AccountRead]:
        with self._factory() as session:
            return [
                AccountRead.model_validate(row) for row in FinanceRepository(session).accounts()
            ]

    def inspect(self, path: Path) -> FileLayout:
        """Look at a file's sheets and headings, and guess what it holds."""
        grids = read_grids(path)
        health = {name for field in self.fields(ImportKind.HEALTH_TABLE) for name in _names(field)}
        finance = {name for field in FINANCE_FIELDS for name in _names(field)}
        sheets, health_matches, finance_matches = [], 0, 0
        for grid in grids:
            if not grid.rows:
                continue
            header = find_header(grid, health | finance)
            headings = {words(value) for value in grid.rows[header]}
            health_matches = max(health_matches, len(headings & health))
            finance_matches = max(finance_matches, len(headings & finance))
            sheets.append(_layout(grid, header))
        is_book = path.suffix.lower().startswith(".xls")
        if has_finance_sheets(grids):
            suggested = ImportKind.FINANCE_DATASHEET
        elif health_matches > finance_matches:
            suggested = ImportKind.HEALTH_DATASHEET if is_book else ImportKind.HEALTH_TABLE
        else:
            suggested = ImportKind.FINANCE_TABLE
        return FileLayout(path=path, suggested=suggested, sheets=tuple(sheets))

    def sheet_layout(self, path: Path, sheet: str, header_row: int) -> SheetLayout:
        """The same sheet read with its headings in another row."""
        grid = _grid(read_grids(path), sheet)
        return _layout(grid, min(max(header_row, 1), max(len(grid.rows), 1)) - 1)

    def suggest_mapping(self, kind: ImportKind, headers: Sequence[str]) -> dict[str, int]:
        """Match headings to fields by name. Each column is used once."""
        found: dict[str, int] = {}
        names = [words(header) for header in headers]
        for field in self.fields(kind):
            wanted = _names(field)
            for index, name in enumerate(names):
                if name and name in wanted and index not in found.values():
                    found[field.key] = index
                    break
        return found

    # --- Preview ----------------------------------------------------------------------

    def preview(
        self,
        request: ImportRequest,
        *,
        today: date | None = None,
        progress: Progress = _nothing,
    ) -> ImportPreview:
        """Read and check every row without saving anything."""
        progress(5, "Reading the file")
        grids = read_grids(request.path)
        with self._factory() as session:
            match request.kind:
                case ImportKind.FINANCE_DATASHEET:
                    preview = _finance_datasheet(session, request, grids, progress)
                case ImportKind.FINANCE_TABLE:
                    preview = _finance_table(session, request, grids, progress)
                case _:
                    preview = _health(session, request, grids, today or date.today())
        progress(100, "Checked")
        return preview

    # --- Saving -----------------------------------------------------------------------

    def commit(
        self,
        preview: ImportPreview,
        *,
        today: date | None = None,
        progress: Progress = _nothing,
    ) -> ImportResult:
        """Save every new row of a preview, or none at all if any of them fails.

        Duplicates are looked for again, as the data may have changed since the preview.
        """
        today = today or date.today()
        rows = [row for row in preview.rows if row.state is RowState.NEW]
        if not rows:
            raise ValidationError("There is nothing new to import")
        added = repeated = 0
        current: ImportRow | None = None
        try:
            with session_scope(self._factory) as session:
                known = _Known(session, [row.transaction for row in rows if row.transaction])
                days = set(HealthRepository(session).entry_dates())
                for number, current in enumerate(rows):
                    if number % _STEP == 0:
                        progress(100 * number // len(rows), f"Saving {number} of {len(rows)}")
                    if current.transaction is not None:
                        if known.take(current.transaction):
                            repeated += 1
                            continue
                        insert_transaction(session, current.transaction)
                    elif current.entry is not None:
                        if current.entry.entry_date in days:
                            repeated += 1
                            continue
                        insert_entry(session, current.entry, today)
                    added += 1
                current = None
                if preview.opening_balances and preview.opening_date:
                    apply_opening_balances(session, preview.opening_balances, preview.opening_date)
        except (PersonalPulseError, SQLAlchemyError) as exc:
            logger.exception("Import rolled back")
            where = f" {current.sheet}, row {current.row}:" if current else ""
            reason = exc if isinstance(exc, PersonalPulseError) else "the database refused it"
            raise ImportFileError(f"Nothing was imported.{where} {reason}") from exc
        logger.info("Imported %d rows, %d were already saved", added, repeated)
        progress(100, "Done")
        return ImportResult(
            added=added,
            duplicates=repeated + preview.count(RowState.DUPLICATE),
            left_out=preview.count(RowState.ERROR),
        )

    @staticmethod
    def save_problems(preview: ImportPreview, path: Path) -> int:
        """Write the rows with problems to a CSV file, with the reason beside each."""
        wrong = [row for row in preview.rows if row.state is RowState.ERROR]
        if not wrong:
            raise ValidationError("No row has a problem")
        width = max(len(preview.headers), *(len(row.original) for row in wrong))
        headers = [*preview.headers, *([""] * (width - len(preview.headers)))]
        save_whole(
            path,
            lambda part: write_csv(
                part,
                ["Sheet", "Row", "Problem", *(csv_text(h) for h in headers)],
                [
                    [
                        csv_text(row.sheet),
                        str(row.row),
                        csv_text(row.message),
                        *(csv_text(cell) for cell in row.original),
                    ]
                    for row in wrong
                ],
            ),
        )
        return len(wrong)


# --- Headings -------------------------------------------------------------------------


def _metrics(session: Session) -> list[MetricRead]:
    return [metric_read(metric) for metric in HealthRepository(session).metrics()]


def _health_fields(metrics: Iterable[MetricRead]) -> list[ImportField]:
    return [
        ImportField(key="date", label="Date", is_required=True),
        *(ImportField(key=m.metric_key, label=labels.metric_title(m)) for m in metrics),
        *_HEALTH_EXTRAS,
    ]


def _names(field: ImportField) -> set[str]:
    return {words(field.label), words(field.key), *_OTHER_NAMES.get(field.key, ())}


def _grid(grids: Sequence[Grid], name: str | None) -> Grid:
    for grid in grids:
        if name is None or grid.name == name:
            return grid
    raise ImportFileError(f"The file has no sheet called “{name}”")


def _layout(grid: Grid, header: int) -> SheetLayout:
    body = [row for row in grid.rows[header + 1 :] if any(value is not None for value in row)]
    return SheetLayout(
        name=grid.name,
        header_row=header + 1,
        headers=tuple(shown(value) for value in (grid.rows[header] if grid.rows else ())),
        samples=tuple(tuple(shown(value) for value in row) for row in body[:3]),
        row_count=len(body),
    )


# --- Duplicates -----------------------------------------------------------------------


def _key(data: TransactionInput | FinanceTransaction) -> Key:
    return (
        data.transaction_date,
        data.transaction_type,
        data.amount_minor,
        data.account_id,
        data.envelope_id,
        data.to_account_id,
        data.to_envelope_id,
        data.title.casefold(),
    )


class _Known:
    """What is already saved. Each saved entry explains one row of the file, so two equal
    purchases on a day are imported twice at first and not at all the second time."""

    def __init__(self, session: Session, wanted: Sequence[TransactionInput]) -> None:
        self._left: Counter[Key] = Counter()
        if wanted:
            days = [data.transaction_date for data in wanted]
            rows = session.scalars(
                select(FinanceTransaction).where(
                    FinanceTransaction.transaction_date.between(min(days), max(days))
                )
            )
            self._left.update(_key(row) for row in rows)

    def take(self, data: TransactionInput) -> bool:
        key = _key(data)
        if self._left[key] <= 0:
            return False
        self._left[key] -= 1
        return True


# --- Finance --------------------------------------------------------------------------


class _Finance:
    """Turns drafts into checked entries."""

    def __init__(self, session: Session) -> None:
        self.repo = FinanceRepository(session)
        self.accounts = [AccountRead.model_validate(row) for row in self.repo.accounts()]
        self.categories = [CategoryRead.model_validate(row) for row in self.repo.categories()]
        self.places = Places(self.accounts)

    def category(
        self, kind: TransactionType, wanted: str | SystemCategory | None
    ) -> CategoryRead | None:
        for category in self.categories:
            if category.category_type is not CATEGORY_TYPE_FOR[kind] or wanted is None:
                continue
            if isinstance(wanted, SystemCategory):
                if category.system_key == wanted:
                    return category
            elif words(category.name) == words(wanted):
                return category
        return None

    def check(self, draft: Draft, **details: Any) -> TransactionInput:
        kind, place = draft.kind, draft.place
        if kind is None or place is None or draft.day is None or draft.amount_minor is None:
            raise ValidationError("The row is not complete")
        category = self.category(kind, draft.category)
        if kind in SPENDING_TYPES and "necessity" not in details and category is not None:
            details["necessity"] = category.default_necessity
        if kind is TransactionType.CREDIT_CARD_SPEND:
            details.setdefault("payment_method", PaymentMethod.CREDIT_CARD)
        target = draft.to_place
        data = validated(
            TransactionInput,
            transaction_date=draft.day,
            transaction_type=kind,
            amount_minor=draft.amount_minor,
            title=draft.description[:120],
            account_id=place.account_id,
            envelope_id=place.envelope_id,
            to_account_id=target.account_id if target else None,
            to_envelope_id=target.envelope_id if target else None,
            category_id=category.id if category else None,
            **details,
        )
        return check_references(self.repo, data)

    def row(self, draft: Draft, data: TransactionInput | None, problem: str | None) -> ImportRow:
        place = self.places.name(draft.place)
        if draft.to_place is not None:
            place += f" → {self.places.name(draft.to_place)}"
        state = RowState.NEW
        if draft.is_ignored:
            state = RowState.IGNORED
        elif problem:
            state = RowState.ERROR
        return ImportRow(
            sheet=draft.sheet,
            row=draft.row,
            state=state,
            day=draft.day,
            description=draft.description,
            amount_minor=draft.amount_minor,
            kind_text=labels.TRANSACTION_TYPE[draft.kind] if draft.kind else "",
            place_text=place,
            message=problem or ". ".join(draft.remarks),
            original=draft.original,
            transaction=data if state is RowState.NEW else None,
        )


def _mark_duplicates(session: Session, rows: list[ImportRow]) -> list[ImportRow]:
    known = _Known(session, [row.transaction for row in rows if row.transaction])
    first: dict[Key, ImportRow] = {}
    marked = []
    for row in rows:
        if row.transaction is None:
            marked.append(row)
            continue
        key = _key(row.transaction)
        if known.take(row.transaction):
            change = {
                "state": RowState.DUPLICATE,
                "message": "Already saved",
                "transaction": None,
            }
            row = row.model_copy(update=change)
        elif key in first:
            text = f"Same as row {first[key].row}. Both will be imported"
            row = row.model_copy(update={"message": ". ".join(filter(None, (row.message, text)))})
        first.setdefault(key, row)
        marked.append(row)
    return marked


def _finance_datasheet(
    session: Session, request: ImportRequest, grids: list[Grid], progress: Progress
) -> ImportPreview:
    finance = _Finance(session)
    found = read_finance(grids, finance.accounts, lambda name: progress(30, f"Reading {name}"))
    rows = []
    for draft in sorted(found.drafts, key=lambda d: d.day or date.min):
        data, problem = None, draft.problem
        if problem is None and not draft.is_ignored:
            try:
                data = finance.check(draft)
            except PersonalPulseError as exc:
                problem = str(exc)
        rows.append(finance.row(draft, data, problem))

    unset = {a.id for a in finance.accounts if a.opening_balance_date is None}
    opening = [
        OpeningBalance(
            account_id=place.account_id, envelope_id=place.envelope_id, amount_minor=amount
        )
        for place, amount in found.opening.items()
        if place.account_id in unset and request.set_opening_balances
    ]
    return ImportPreview(
        request=request,
        headers=(),
        rows=_mark_duplicates(session, rows),
        checks=[
            SheetCheck(
                sheet=total.sheet,
                name=total.name,
                in_file=format_inr(total.in_file),
                read=format_inr(total.read),
                agrees=total.in_file == total.read,
            )
            for total in found.totals
        ],
        remarks=found.remarks,
        opening_balances=opening,
        opening_date=found.opening_date,
    )


def _finance_table(
    session: Session, request: ImportRequest, grids: list[Grid], progress: Progress
) -> ImportPreview:
    mapping = request.mapping
    if "date" not in mapping:
        raise ValidationError("Choose the column that holds the date", field="date")
    if not mapping.keys() & {"amount", "debit", "credit"}:
        raise ValidationError("Choose the column that holds the amount", field="amount")
    grid = _grid(grids, request.sheet)
    finance = _Finance(session)
    rows = []
    for index in range(request.header_row, len(grid.rows)):
        if index % 500 == 0:
            progress(10 + 80 * index // len(grid.rows), f"Checking row {index}")
        cells = {key: grid.at(index, column) for key, column in mapping.items()}
        if all(value is None for value in cells.values()):
            continue
        draft = Draft(
            grid.name,
            index + 1,
            None,
            shown(cells.get("description")) or shown(cells.get("payee")) or NO_DESCRIPTION,
            None,
            original=tuple(shown(value) for value in grid.rows[index]),
        )
        data, problem = None, None
        try:
            details = _read_row(finance, request, draft, cells)
            if draft.amount_minor == 0:
                draft.is_ignored = True
                draft.remarks.append("Zero amount")
            else:
                data = finance.check(draft, **details)
        except PersonalPulseError as exc:
            problem = str(exc)
        rows.append(finance.row(draft, data, problem))
    return ImportPreview(
        request=request,
        headers=tuple(shown(value) for value in grid.rows[request.header_row - 1]),
        rows=_mark_duplicates(session, rows),
    )


def _read_row(
    finance: _Finance, request: ImportRequest, draft: Draft, cells: dict[str, Any]
) -> dict[str, Any]:
    """Fill in a draft from mapped cells. Returns the details that it has no place for."""
    draft.day = read_date(cells.get("date"), day_first=request.day_first)
    draft.place = _place(finance, cells, "account", "envelope") or _default_place(request)
    draft.to_place = _place(finance, cells, "to_account", "to_envelope")
    signed = _signed_amount(request, cells)
    draft.amount_minor = abs(signed)
    draft.kind = _kind(finance, draft, shown(cells.get("type")), is_credit=signed > 0)
    if draft.kind not in MOVEMENT_TYPES and draft.to_place is not None:
        raise ValidationError("Only transfers have a destination account")

    named = shown(cells.get("category"))
    if named:
        draft.category = named
        if finance.category(draft.kind, named) is None:
            draft.remarks.append(f"There is no category “{named}”, so it is left blank")
    elif draft.kind in SPENDING_TYPES:
        draft.category = category_for(draft.description)
    elif draft.category is None and draft.kind in (TransactionType.INCOME, TransactionType.REFUND):
        guess = credit_kind(draft.description)
        draft.category = guess[1] if guess and guess[0] is draft.kind else None

    details: dict[str, Any] = {
        "merchant": shown(cells.get("payee"))[:120] or None,
        "notes": shown(cells.get("notes")) or None,
    }
    if tags := shown(cells.get("tags")):
        details["tags"] = tuple(tag.strip() for tag in tags.split(",") if tag.strip())
    for key, field, choices in (
        ("necessity", "necessity", labels.NECESSITY),
        ("review", "justification", labels.JUSTIFICATION),
        ("payment_method", "payment_method", labels.PAYMENT_METHOD),
    ):
        text = shown(cells.get(key))
        if text:
            details[field] = _choice(text, choices)
    return details


def _signed_amount(request: ImportRequest, cells: dict[str, Any]) -> int:
    """Positive for money in, negative for money out."""
    debit, credit = read_amount(cells.get("debit")), read_amount(cells.get("credit"))
    if debit and credit:
        raise ValidationError("The row has money both in and out")
    if debit:
        return -abs(debit)
    if credit:
        return abs(credit)
    amount = read_amount(cells.get("amount"))
    if amount is None:
        if debit is None and credit is None:
            raise ValidationError("The amount is missing", field="amount")
        return 0
    # Without a type, a plain list of positive amounts is usually a list of spending.
    return amount if request.positive_is_income or amount < 0 else -amount


def _default_place(request: ImportRequest) -> Place:
    if request.account_id is None:
        raise ValidationError("The row names no account, and no usual one was chosen")
    return Place(request.account_id, request.envelope_id)


def _place(finance: _Finance, cells: dict[str, Any], key: str, part: str) -> Place | None:
    name, envelope = shown(cells.get(key)), shown(cells.get(part))
    if not name:
        return None
    for account in finance.accounts:
        if words(account.name) == words(name):
            if not envelope:
                return Place(account.id)
            for found in account.envelopes:
                if words(found.name) == words(envelope):
                    return Place(account.id, found.id)
            raise ValidationError(f"{account.name} has no envelope “{envelope}”")
    raise ValidationError(f"There is no account “{name}”")


def _kind(finance: _Finance, draft: Draft, text: str, *, is_credit: bool) -> TransactionType:
    assert draft.place is not None
    account_id = draft.place.account_id
    on_card = any(
        a.id == account_id and a.account_type is AccountType.CREDIT_CARD for a in finance.accounts
    )
    spending = TransactionType.CREDIT_CARD_SPEND if on_card else TransactionType.EXPENSE
    if text and words(text) not in ("credit", "cr", "deposit"):
        known = {words(label): kind for kind, label in labels.TRANSACTION_TYPE.items()}
        known |= {words(kind.value): kind for kind in TransactionType} | _TYPE_WORDS
        if words(text) not in known:
            raise ValidationError(f"“{text}” is not a type of transaction")
        kind = known[words(text)]
        return spending if kind in SPENDING_TYPES else kind
    if text or is_credit:
        if guess := credit_kind(draft.description):
            draft.category = guess[1]
            return guess[0]
        draft.category = SystemCategory.REIMBURSEMENT
        draft.remarks.append("Not explained, so it is kept out of income")
        return TransactionType.REFUND
    if draft.to_place is not None:
        return (
            TransactionType.CARD_SETTLEMENT
            if draft.to_place == finance.places.card
            else TransactionType.TRANSFER
        )
    if not on_card and is_card_bill(draft.description) and finance.places.card:
        draft.to_place = finance.places.card
        return TransactionType.CARD_SETTLEMENT
    if not on_card and is_cash_withdrawal(draft.description) and finance.places.cash:
        draft.to_place, draft.category = finance.places.cash, SystemCategory.CASH_WITHDRAWAL
        return TransactionType.TRANSFER
    return spending


def _choice(
    text: str, choices: dict[Necessity, str] | dict[Justification, str] | dict[PaymentMethod, str]
) -> Any:
    for value, label in choices.items():
        if words(text) in (words(label), words(value.value)):
            return value
    raise ValidationError(f"“{text}” is not one of {', '.join(choices.values())}")


# --- Health ---------------------------------------------------------------------------


class _Found(Schema):
    """One table of daily values: where its headings are and what each column holds."""

    header: int
    mapping: dict[str, int]


def _health(
    session: Session, request: ImportRequest, grids: list[Grid], today: date
) -> ImportPreview:
    metrics = {metric.metric_key: metric for metric in _metrics(session)}
    models = {metric.metric_key: metric for metric in HealthRepository(session).metrics()}
    fields = _health_fields(metrics.values())
    tables: list[tuple[Grid, _Found]] = []
    remarks: list[str] = []
    if request.kind is ImportKind.HEALTH_TABLE:
        if "date" not in request.mapping:
            raise ValidationError("Choose the column that holds the date", field="date")
        if len(request.mapping) < 2:
            raise ValidationError("Choose at least one column besides the date")
        grid = _grid(grids, request.sheet)
        tables.append((grid, _Found(header=request.header_row - 1, mapping=request.mapping)))
    else:
        for grid in grids:
            found = _health_table(grid, fields)
            if found is not None:
                tables.append((grid, found))
            elif grid.rows:
                remarks.append(
                    f"{grid.name}: no Date heading beside two or more others, so it was not read."
                )
        if not tables:
            raise ImportFileError(
                "No daily health records were found. A sheet needs a Date heading beside "
                "others such as Weight (kg) and Steps"
            )

    saved = set(HealthRepository(session).entry_dates())
    seen: dict[date, str] = {}
    rows: list[ImportRow] = []
    checks: list[SheetCheck] = []
    for grid, found in tables:
        start = len(rows)
        for index in range(found.header + 1, len(grid.rows)):
            cells = {key: grid.at(index, column) for key, column in found.mapping.items()}
            first = cells.pop("date")
            if words(first) in ("metric", "total", "average") and request.kind is (
                ImportKind.HEALTH_DATASHEET
            ):
                break  # The summary below the records.
            if all(value is None for value in cells.values()):
                continue  # A date prepared for later.
            rows.append(_health_row(grid, index, request, cells, first, metrics, models, today))
            row = rows[-1]
            if row.entry is None or row.day is None:
                continue
            change: dict[str, Any] = {}
            if row.day in saved:
                change = {
                    "state": RowState.DUPLICATE,
                    "message": "This day already has an entry, which is kept",
                }
            elif row.day in seen:
                change = {
                    "state": RowState.ERROR,
                    "message": f"The same day is also in {seen[row.day]}",
                }
            seen.setdefault(row.day, f"{grid.name}, row {index + 1}")
            if change:
                rows[-1] = row.model_copy(update={**change, "entry": None})
        entries = [row.entry for row in rows[start:] if row.entry]
        # Totals in the sheet cover rows that are skipped here too, so compare only whole reads.
        if len(entries) == len(rows) - start:
            checks += _health_checks(grid, entries, models)
    return ImportPreview(
        request=request,
        headers=tuple(shown(value) for value in tables[0][0].rows[tables[0][1].header]),
        rows=rows,
        checks=checks,
        remarks=remarks,
    )


def _health_table(grid: Grid, fields: list[ImportField]) -> _Found | None:
    known = {name: field.key for field in fields for name in _names(field)}
    for index, row in enumerate(grid.rows[:25]):
        mapping: dict[str, int] = {}
        for column, value in enumerate(row):
            key = known.get(words(value))
            if key is not None:
                mapping.setdefault(key, column)
        if "date" in mapping and len(mapping) >= 3:
            return _Found(header=index, mapping=mapping)
    return None


def _health_row(
    grid: Grid,
    index: int,
    request: ImportRequest,
    cells: dict[str, Any],
    day_cell: Any,
    metrics: dict[str, MetricRead],
    models: dict[str, Any],
    today: date,
) -> ImportRow:
    day, entry, problem = None, None, ""
    try:
        day = read_date(day_cell, day_first=request.day_first)
        if day > today:
            raise ValidationError("An entry cannot be for a day still to come")
        values = {
            key: _metric_cell(metrics[key], value)
            for key, value in cells.items()
            if key in metrics and value is not None
        }
        for key, value in values.items():
            clean_value(models[key], value)
        entry = validated(
            HealthEntryInput,
            entry_date=day,
            sleep_start=_time_cell(cells.get("asleep")),
            wake_time=_time_cell(cells.get("awake")),
            values=values,
            notes=shown(cells.get("notes")) or None,
        )
    except PersonalPulseError as exc:
        problem, entry = str(exc), None
    logged = [
        f"{metrics[key].display_name} {shown(value)}"
        for key, value in cells.items()
        if key in metrics and value is not None
    ]
    return ImportRow(
        sheet=grid.name,
        row=index + 1,
        state=RowState.ERROR if problem else RowState.NEW,
        day=day,
        description=", ".join(logged) or shown(cells.get("notes")),
        kind_text="Health entry",
        message=problem,
        original=tuple(shown(value) for value in grid.rows[index]),
        entry=entry,
    )


def _metric_cell(metric: MetricRead, value: Any) -> bool | int | float | str:
    if metric.data_type is MetricDataType.BOOLEAN:
        text = words(shown(value))
        if text in ("yes", "y", "true", "1", "done"):
            return True
        if text in ("no", "n", "false", "0"):
            return False
        raise ValidationError(f"{metric.display_name} must be yes or no")
    if metric.is_numeric:
        try:
            return read_number(value)
        except ValidationError as exc:
            raise ValidationError(f"{metric.display_name}: {exc}") from exc
    text = shown(value)
    # Match choices whatever their capitals.
    return next((o for o in metric.options if o.casefold() == text.casefold()), text)


def _time_cell(value: Any) -> time | None:
    if isinstance(value, datetime):
        return value.time()
    if isinstance(value, time):
        return value
    return parse_time(shown(value))


def _health_checks(
    grid: Grid, entries: list[HealthEntryInput], models: dict[str, Any]
) -> list[SheetCheck]:
    """Compare the sheet's own summary, if it has one, with the rows that were read."""

    def numbers(key: MetricKey) -> list[float]:
        found = (entry.values.get(key) for entry in entries)
        return [float(value) for value in found if value is not None and not isinstance(value, str)]

    target = int(models[MetricKey.STEPS].default_target or 0)
    figures = {
        "Average Weight (kg)": average_of(numbers(MetricKey.WEIGHT)),
        "Average Sleep (hrs)": average_of(numbers(MetricKey.SLEEP)),
        "Total Steps": total_of(numbers(MetricKey.STEPS)),
        "Average Daily Steps": average_of(numbers(MetricKey.STEPS)),
        f"Days with {labels.format_number(target)}+ Steps": sum(
            value >= target for value in numbers(MetricKey.STEPS)
        ),
        "Average Water (L)": average_of(numbers(MetricKey.WATER)),
        "Total Workout (min)": total_of(numbers(MetricKey.WORKOUT_MIN)),
        "Average Calories Intake": average_of(numbers(MetricKey.CALORIES)),
        "Average Mood (1-5)": average_of(numbers(MetricKey.MOOD)),
    }
    by_name = {words(name): (name, value) for name, value in figures.items()}
    checks = []
    for row in grid.rows:
        for column, cell in enumerate(row[:-1]):
            if words(cell) in by_name and is_number(row[column + 1]):
                name, value = by_name[words(cell)]
                in_file = float(row[column + 1])
                checks.append(
                    SheetCheck(
                        sheet=grid.name,
                        name=name,
                        in_file=labels.format_number(in_file),
                        read=labels.format_number(value),
                        agrees=value is not None
                        and math.isclose(in_file, float(value), abs_tol=0.0051),
                    )
                )
    return checks
