"""Understands the user's own workbooks: a finance sheet for each month, and health logs.

A finance sheet has one block of Credit, Debit and Description columns for each envelope and
bank, side by side, sharing one date column. Money that moves between two blocks is written
in both, so the two sides are matched here and become one transfer.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import date, datetime

from openpyxl.utils import get_column_letter

from app.core.constants import (
    AccountType,
    BudgetBucket,
    SystemCategory,
    TransactionType,
)
from app.core.date_utils import month_range
from app.core.exceptions import ImportFileError, ValidationError
from app.schemas.finance import AccountRead
from app.services.system.import_files import Grid, is_number, read_amount, read_date, shown, words

NO_DESCRIPTION = "No description"
_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
_SHEET_MONTH = re.compile(r"^\s*([a-z]{3})[a-z]*\.?\s*[-_ /]*\s*(\d{4})\s*$", re.IGNORECASE)
_TITLE_ROWS = 4  # How far above the headings a block's name may be.

# The first rule that matches a description decides. Whole words only.
_EXPENSE_RULES: tuple[tuple[str, str], ...] = (
    (r"hand exp\w*", "Hand Expense"),
    (r"recharge|data pack|broadband|internet|wifi|jio|airtel|vodafone", "Mobile & Internet"),
    (r"insurance|health ?care|premium|lic", "Insurance"),
    (r"loan|emi|capital", "Loan & EMI"),
    (
        r"petrol|diesel|fuel|fastag|toll|bus|train|cab|auto|uber|ola|(?:car|bike) service",
        "Fuel & Transport",
    ),
    (r"medical|medicine|tablets?|syrup|doctor|hospital|pharmacy|clinic", "Medical"),
    (r"gym|fitness", "Gym & Fitness"),
    (r"class|course|fees for|tuition|school|college", "Education & Courses"),
    (r"rent|house rent", "Rent & Housing"),
    (r"electricity|eb bill|current bill|water bill|gas|cylinder", "Utilities"),
    (
        r"super ?market|grocer(y|ies)|dept|department store|fish|egg|oil|vegetables?|fruits?"
        r"|milk|rice",
        "Groceries",
    ),
    (
        r"snacks?|biscuit|coffee|tea|lunch|dinner|breakfast|tiffin|chocolate|sweets?|soda|hotel|swiggy|zomato",
        "Dining Out",
    ),
    (r"netflix|hotstar|prime|spotify|subscription", "Subscriptions"),
    (r"amazon|flipkart|dress|shopping|myntra|toys", "Shopping"),
    (r"movie|cinema|game", "Entertainment"),
    (r"gifts?|marriage|donation|temple", "Gifts & Donations"),
    (r"fees?|charges?|registration|fine", "Fees & Charges"),
    (r"bulb|knife|mixer|grinder|battery", "Household Items"),
    (r"(for )?home|family", "Family Support"),
)


def category_for(description: str) -> str | None:
    """The name of a default expense category that suits a description, if one does."""
    text = words(description)
    for pattern, name in _EXPENSE_RULES:
        if re.search(rf"\b(?:{pattern})\b", text):
            return name
    return None


def credit_kind(description: str) -> tuple[TransactionType, str | SystemCategory] | None:
    """What a credit is, from its description. ``None`` if that does not say."""
    text = words(description)
    rules: tuple[tuple[str, TransactionType, str | SystemCategory], ...] = (
        (r"salary", TransactionType.INCOME, SystemCategory.SALARY),
        (r"bonus|incentive", TransactionType.INCOME, SystemCategory.BONUS),
        (r"refund|cashback|reversal", TransactionType.REFUND, SystemCategory.REFUND),
        (r"allowance", TransactionType.REFUND, SystemCategory.ALLOWANCE_RECEIVED),
        (r"reimburse\w*|office|return\w*", TransactionType.REFUND, SystemCategory.REIMBURSEMENT),
        (r"interest", TransactionType.INCOME, "Interest"),
    )
    for pattern, kind, key in rules:
        if re.search(rf"\b(?:{pattern})\b", text):
            return kind, key
    return None


def is_carried_forward(description: str) -> bool:
    return bool(re.search(r"\blast month bal\w*", words(description)))


def is_card_bill(description: str) -> bool:
    return bool(re.search(r"\bcredit card\b|\bcc bill\b|\bcard bill\b", words(description)))


def is_cash_withdrawal(description: str) -> bool:
    return bool(re.search(r"\bcash withdraw\w*|\batm\b", words(description)))


@dataclass(frozen=True, slots=True)
class Place:
    account_id: int
    envelope_id: int | None = None


@dataclass(slots=True)
class Draft:
    """One entry to import, before it is checked against the database."""

    sheet: str
    row: int
    day: date | None
    description: str
    amount_minor: int | None
    place: Place | None = None
    to_place: Place | None = None
    kind: TransactionType | None = None
    category: str | SystemCategory | None = None
    remarks: list[str] = field(default_factory=list)
    problem: str | None = None
    is_ignored: bool = False
    original: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Total:
    """A total in the workbook, and the same total of what was read."""

    sheet: str
    name: str
    in_file: int
    read: int


@dataclass(slots=True)
class FinanceSheets:
    drafts: list[Draft] = field(default_factory=list)
    totals: list[Total] = field(default_factory=list)
    remarks: list[str] = field(default_factory=list)
    opening: dict[Place, int] = field(default_factory=dict)
    opening_date: date | None = None


def sheet_month(name: str) -> date | None:
    """``Jan - 2026`` and ``March - 2026`` name a month. ``Year - 2026`` does not."""
    match = _SHEET_MONTH.match(name)
    if match and match[1].lower() in _MONTHS:
        return date(int(match[2]), _MONTHS.index(match[1].lower()) + 1, 1)
    return None


def has_finance_sheets(grids: Iterable[Grid]) -> bool:
    return any(sheet_month(grid.name) and _header_row(grid) is not None for grid in grids)


# --- Places ---------------------------------------------------------------------------


class Places:
    """Finds the account or envelope that a heading or description names."""

    def __init__(self, accounts: list[AccountRead]) -> None:
        self._accounts = accounts
        self.primary = next((a for a in accounts if a.envelopes), None)
        self.card = self._of_type(AccountType.CREDIT_CARD)
        self.cash = self._of_type(AccountType.CASH)

    def _of_type(self, kind: AccountType) -> Place | None:
        return next((Place(a.id) for a in self._accounts if a.account_type is kind), None)

    def named(self, text: str) -> Place | None:
        """``Canara Bank``, ``Canara``, ``Family Expenses`` or ``Family``."""
        wanted = words(text).split()
        if not wanted:
            return None
        for account in self._accounts:
            if account.account_type is AccountType.BANK:
                if words(account.name).split()[:1] == wanted[:1]:
                    return Place(account.id)
        if self.primary is not None:
            for envelope in self.primary.envelopes:
                first = words(envelope.name).split()[:1]
                usual = {
                    BudgetBucket.NEEDS: "family",
                    BudgetBucket.WANTS: "personal",
                    BudgetBucket.SAVINGS: "savings",
                }[envelope.bucket]
                if wanted[:1] == first or wanted[0] == usual:
                    return Place(self.primary.id, envelope.id)
        return None

    def name(self, place: Place | None) -> str:
        for account in self._accounts:
            if place is not None and account.id == place.account_id:
                for envelope in account.envelopes:
                    if envelope.id == place.envelope_id:
                        return f"{account.name} · {envelope.name}"
                return account.name
        return ""


# --- One month ------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Block:
    place: Place
    credit: int
    debit: int
    description: int


@dataclass(slots=True)
class _Side:
    """One cell with money in it: one side of an entry."""

    row: int
    day: date
    place: Place
    is_credit: bool
    amount: int
    description: str
    is_first_row: bool
    is_used: bool = False
    remarks: list[str] = field(default_factory=list)


def _header_row(grid: Grid) -> int | None:
    for index, row in enumerate(grid.rows[:15]):
        names = [words(value) for value in row]
        if names.count("credit") >= 1 and names.count("debit") >= 1:
            return index
    return None


def read_finance(
    grids: Iterable[Grid], accounts: list[AccountRead], progress: Callable[[str], None]
) -> FinanceSheets:
    places = Places(accounts)
    found = FinanceSheets()
    months: list[tuple[date, Grid]] = []
    for grid in grids:
        month = sheet_month(grid.name)
        if month is not None:
            months.append((month, grid))
    months.sort(key=lambda item: item[0])
    for month, grid in months:
        progress(grid.name)
        _Month(grid, month, places, found).read()
    if not found.drafts and not found.totals:
        raise ImportFileError(
            "No monthly sheets were found. Their names should look like “Jan - 2026”, with "
            "Credit, Debit and Description columns"
        )
    settled = {
        d.day.replace(day=1) for d in found.drafts if _is(d, TransactionType.CARD_SETTLEMENT)
    }
    bought = {
        d.day.replace(day=1) for d in found.drafts if _is(d, TransactionType.CREDIT_CARD_SPEND)
    }
    if settled and len(bought) < len(months):
        found.remarks.append(
            "Card bills are payments to the card, not spending. Months without a list of card "
            "purchases will show less spending than the workbook does."
        )
    return found


def _is(draft: Draft, kind: TransactionType) -> bool:
    return draft.kind is kind and draft.day is not None


class _Month:
    def __init__(self, grid: Grid, month: date, places: Places, found: FinanceSheets) -> None:
        self._grid = grid
        self._month = month
        self._places = places
        self._found = found
        self._sides: list[_Side] = []

    def read(self) -> None:
        header = _header_row(self._grid)
        if header is None:
            self._found.remarks.append(
                f"{self._grid.name}: no Credit and Debit columns, so it was not read."
            )
            return
        blocks = self._blocks(header)
        end = self._end(header)
        self._read_blocks(blocks, header, end)
        self._read_totals(blocks, end)
        self._read_opening(blocks, header)
        self._pair()
        self._explain()
        self._read_card(header, end)
        self._note_trackers(blocks, header)

    def _blocks(self, header: int) -> list[_Block]:
        names = [words(value) for value in self._grid.rows[header]]
        blocks = []
        for credit, name in enumerate(names):
            if name != "credit":
                continue
            following = names[credit + 1 : credit + 4]
            if "debit" not in following:
                continue
            debit = credit + 1 + following.index("debit")
            description = debit + 1
            place = self._title(header, credit, description)
            if place is None:
                self._found.remarks.append(
                    f"{self._grid.name}: the columns from {_letter(credit)} belong to no account "
                    "in the app, so they were not read."
                )
                continue
            blocks.append(_Block(place, credit, debit, description))
        return blocks

    def _title(self, header: int, first: int, last: int) -> Place | None:
        for row in range(header - 1, max(header - _TITLE_ROWS, -1), -1):
            for column in range(first, last + 1):
                value = self._grid.at(row, column)
                if isinstance(value, str) and (place := self._places.named(value)):
                    return place
        return None

    def _end(self, header: int) -> int:
        """Entries stop above the first total."""
        for row in range(header + 1, len(self._grid.rows)):
            if any("total money spend" in words(value) for value in self._grid.rows[row]):
                return row
        return len(self._grid.rows)

    def _read_blocks(self, blocks: list[_Block], header: int, end: int) -> None:
        day = self._month
        sums: dict[int, int] = {}
        for row in range(header + 1, end):
            written = self._grid.at(row, 0)
            has_date = isinstance(written, (date, str)) and bool(shown(written))
            remarks: list[str] = []
            if has_date:
                try:
                    day = self._day(read_date(written), remarks)
                except ValidationError:
                    remarks.append(f"“{shown(written)}” is not a date, so the one above was used")
            if not has_date and self._is_sum_row(row, blocks, sums):
                continue
            for block in blocks:
                description = shown(self._grid.at(row, block.description))
                # Beside both a credit and a debit, the description is the debit's.
                both = all(self._grid.at(row, c) for c in (block.credit, block.debit))
                for column, is_credit in ((block.credit, True), (block.debit, False)):
                    try:
                        amount = read_amount(self._grid.at(row, column))
                    except ValidationError as exc:
                        self._problem(row, day, description, block.place, str(exc))
                        continue
                    if amount is None:
                        continue
                    sums[column] = sums.get(column, 0) + amount
                    if amount < 0:
                        is_credit, amount = not is_credit, -amount
                    if amount == 0:
                        self._ignore(row, day, description, block.place)
                        continue
                    self._sides.append(
                        _Side(
                            row,
                            day,
                            block.place,
                            is_credit,
                            amount,
                            "" if both and is_credit else description,
                            row == header + 1,
                            remarks=list(remarks),
                        )
                    )

    def _is_sum_row(self, row: int, blocks: list[_Block], sums: dict[int, int]) -> bool:
        """The unlabelled row of column totals: no text, and every figure a sum so far."""
        seen = False
        for block in blocks:
            if self._grid.at(row, block.description) is not None:
                return False
            for column in (block.credit, block.debit):
                value = self._grid.at(row, column)
                if value is None:
                    continue
                if not is_number(value) or read_amount(value) != sums.get(column, 0):
                    return False
                seen = seen or value != 0
        return seen

    def _day(self, written: date, remarks: list[str]) -> date:
        """Put a date in the sheet's month when only the year, or day and month, are wrong."""
        month = self._month
        if (written.year, written.month) == (month.year, month.month):
            return written
        if written.month == month.month:
            last = month_range(month).end.day
            return month.replace(day=min(written.day, last))
        if written.day == month.month and written.month <= 12:
            return month.replace(day=written.month)
        remarks.append("The date is outside this sheet's month")
        return written

    def _original(self, row: int) -> tuple[str, ...]:
        return tuple(shown(value) for value in self._grid.rows[row])

    def _draft(
        self, row: int, day: date, description: str, amount: int | None, place: Place
    ) -> Draft:
        draft = Draft(
            self._grid.name,
            row + 1,
            day,
            description or NO_DESCRIPTION,
            amount,
            place,
            original=self._original(row),
        )
        self._found.drafts.append(draft)
        return draft

    def _problem(self, row: int, day: date, description: str, place: Place, text: str) -> None:
        self._draft(row, day, description, None, place).problem = text

    def _ignore(self, row: int, day: date, description: str, place: Place) -> None:
        if description:
            draft = self._draft(row, day, description, 0, place)
            draft.is_ignored = True
            draft.remarks.append("Zero, so nothing was due")

    # --- Totals and balances ----------------------------------------------------------

    def _right_of(self, row: int, column: int) -> int | None:
        for offset in range(1, 4):
            value = self._grid.at(row, column + offset)
            if is_number(value):
                return read_amount(value)
            if value is not None:
                return None
        return None

    def _read_totals(self, blocks: list[_Block], end: int) -> None:
        for block in blocks:
            sides = [side for side in self._sides if side.place == block.place]
            credit = sum(side.amount for side in sides if side.is_credit)
            debit = sum(side.amount for side in sides if not side.is_credit)
            for row in range(end, min(end + 6, len(self._grid.rows))):
                label = words(self._grid.at(row, block.credit))
                value = self._right_of(row, block.credit)
                if value is None:
                    continue
                if label == "total money spend":
                    self._total(block.place, "Total Money Spend", value, debit)
                elif label == "balance amount":
                    self._total(block.place, "Balance Amount", value, credit - debit)

    def _total(self, place: Place, name: str, in_file: int, read: int) -> None:
        name = f"{self._places.name(place)}, {name}"
        self._found.totals.append(Total(self._grid.name, name, in_file, read))

    def _read_opening(self, blocks: list[_Block], header: int) -> None:
        """Only the first month's, because later ones follow from the entries."""
        if self._found.opening_date not in (None, self._month):
            return
        self._found.opening_date = self._month
        for block in blocks:
            for row in range(max(header - _TITLE_ROWS, 0), header):
                if words(self._grid.at(row, block.credit)) == "available":
                    value = self._right_of(row, block.credit)
                    if value is not None:
                        self._found.opening[block.place] = value

    # --- Working out what each side is ------------------------------------------------

    def _pair(self) -> None:
        """Turn the two sides of one movement into a transfer."""
        for side in self._open(credit=True):
            if is_carried_forward(side.description):
                side.is_used = True
                draft = self._draft(side.row, side.day, side.description, side.amount, side.place)
                draft.is_ignored = True
                draft.remarks.append("The app carries balances forward by itself")
        for side in self._sides:
            if side.is_credit and side.is_first_row and self._is_salary(side):
                self._save(side, TransactionType.INCOME, SystemCategory.SALARY, title="Salary")

        def same_row(out: _Side, into: _Side) -> bool:
            return out.row == into.row

        def same_words(out: _Side, into: _Side) -> bool:
            return bool(words(out.description)) and words(out.description) == words(
                into.description
            )

        def named(out: _Side, into: _Side) -> bool:
            return self._points(out, "to", into.place) or self._points(into, "from", out.place)

        for matches in (same_row, same_words, named):
            for into in self._open(credit=True):
                if credit_kind(into.description) is not None:
                    continue
                for out in self._open(credit=False):
                    if out.amount == into.amount and out.place != into.place and matches(out, into):
                        self._move(out, into.place, into.description)
                        into.is_used = True
                        break

    def _open(self, *, credit: bool) -> list[_Side]:
        return [s for s in self._sides if s.is_credit is credit and not s.is_used]

    def _is_salary(self, side: _Side) -> bool:
        primary = self._places.primary
        return (
            primary is not None
            and side.place.account_id == primary.id
            and credit_kind(side.description) is None
        )

    def _named_end(self, side: _Side, word: str) -> Place | None:
        """The place in ``To Family`` or ``From SBI``."""
        text = words(side.description)
        return self._places.named(text[len(word) + 1 :]) if text.startswith(f"{word} ") else None

    def _points(self, side: _Side, word: str, place: Place) -> bool:
        end = self._named_end(side, word)
        return end is not None and (end == place or end == Place(place.account_id))

    def _explain(self) -> None:
        """Decide the sides that have no partner from their description alone."""
        for side in self._sides:
            if side.is_used:
                continue
            if side.is_credit:
                self._explain_credit(side)
            else:
                self._explain_debit(side)

    def _explain_credit(self, side: _Side) -> None:
        known = credit_kind(side.description)
        source = self._named_end(side, "from")
        if known is not None:
            self._save(side, *known)
        elif source is not None and source != side.place:
            side.remarks.append("The other side was not found, so check both balances")
            draft = self._save(side, TransactionType.TRANSFER, None)
            draft.place, draft.to_place = source, side.place
        else:
            side.remarks.append("Not explained, so it is kept out of income")
            self._save(side, TransactionType.REFUND, SystemCategory.REIMBURSEMENT)

    def _explain_debit(self, side: _Side) -> None:
        target = self._named_end(side, "to")
        if target is not None and target != side.place:
            side.remarks.append("The other side was not found, so check both balances")
            self._move(side, target)
        elif is_card_bill(side.description) and self._places.card:
            draft = self._save(side, TransactionType.CARD_SETTLEMENT, SystemCategory.CARD_BILL)
            draft.to_place = self._places.card
        elif is_cash_withdrawal(side.description) and self._places.cash:
            draft = self._save(side, TransactionType.TRANSFER, SystemCategory.CASH_WITHDRAWAL)
            draft.to_place = self._places.cash
        else:
            self._save(side, TransactionType.EXPENSE, category_for(side.description))

    def _move(self, out: _Side, target: Place, other_text: str = "") -> None:
        same_account = out.place.account_id == target.account_id
        draft = self._save(
            out,
            TransactionType.TRANSFER,
            SystemCategory.ENVELOPE_TRANSFER if same_account else SystemCategory.ACCOUNT_TRANSFER,
            title=out.description or other_text or "Transfer",
        )
        draft.to_place = target

    def _save(
        self,
        side: _Side,
        kind: TransactionType,
        category: str | SystemCategory | None,
        *,
        title: str | None = None,
    ) -> Draft:
        side.is_used = True
        draft = self._draft(side.row, side.day, title or side.description, side.amount, side.place)
        draft.kind, draft.category = kind, category
        draft.remarks += side.remarks
        return draft

    # --- Beside the blocks ------------------------------------------------------------

    def _read_card(self, header: int, end: int) -> None:
        """The card list: a date, an amount and a description under “Credit card”."""
        title = next(
            (
                (row, column)
                for row in range(header + 1)
                for column, value in enumerate(self._grid.rows[row])
                if words(value) == "credit card"
            ),
            None,
        )
        if title is None or self._places.card is None:
            return
        day = self._month
        for row in range(title[0] + 1, end):
            cells = [self._grid.at(row, title[1] + offset) for offset in range(3)]
            number = next((value for value in cells if is_number(value)), None)
            text = next((value for value in cells if isinstance(value, str)), "")
            remarks: list[str] = []
            written = next((value for value in cells if isinstance(value, datetime)), None)
            if written is not None:
                day = self._day(written.date(), remarks)
            if number is None or words(text).startswith("total"):
                continue
            amount = read_amount(number)
            if not amount:
                continue
            if written is None and not text:
                continue  # A sum under the list.
            draft = self._draft(row, day, text.strip(), abs(amount), self._places.card)
            draft.remarks += remarks
            if amount < 0 or credit_kind(text) is not None:
                draft.kind, draft.category = TransactionType.REFUND, SystemCategory.REFUND
            else:
                draft.kind, draft.category = TransactionType.CREDIT_CARD_SPEND, category_for(text)

    def _note_trackers(self, blocks: list[_Block], header: int) -> None:
        """Columns past the last block that hold purchase or installment plans."""
        last = max((block.description for block in blocks), default=0)
        names = [
            shown(value)
            for value in self._grid.rows[header][last + 1 :]
            if isinstance(value, str) and "credit card" not in words(value)
        ]
        has_card = any(words(v) == "credit card" for v in self._grid.rows[max(header - 2, 0)])
        if names and not has_card:
            self._found.remarks.append(
                f"{self._grid.name}: {' and '.join(names)} can be added under Goals. "
                "Plans are not imported."
            )


def _letter(column: int) -> str:
    return get_column_letter(column + 1)
