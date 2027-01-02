"""DTOs for importing files: the layout found, the choices made, the preview and the result."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from pydantic import Field

from app.core.constants import ImportKind, RowState
from app.schemas.common import Schema
from app.schemas.finance import OpeningBalance, TransactionInput
from app.schemas.health import HealthEntryInput


class ImportField(Schema):
    """Something a column can hold. ``key`` identifies it in a mapping."""

    key: str
    label: str
    is_required: bool = False


class SheetLayout(Schema):
    """One sheet read as a plain table."""

    name: str
    header_row: int = Field(description="Counted from 1, as spreadsheets do.")
    headers: tuple[str, ...]
    samples: tuple[tuple[str, ...], ...] = Field(description="The first few rows, as text.")
    row_count: int


class FileLayout(Schema):
    path: Path
    suggested: ImportKind
    sheets: tuple[SheetLayout, ...]


class ImportRequest(Schema):
    """``mapping`` is field key to column number, from 0. Datasheets do not need one."""

    path: Path
    kind: ImportKind
    sheet: str | None = None
    header_row: int = 1
    mapping: dict[str, int] = Field(default_factory=dict)
    account_id: int | None = Field(default=None, description="For rows that name no account.")
    envelope_id: int | None = None
    day_first: bool = Field(default=True, description="Read 03/04 as 3 April.")
    positive_is_income: bool = Field(
        default=False, description="For one amount column without a type."
    )
    set_opening_balances: bool = Field(
        default=True, description="From the first month of a datasheet, where none is set yet."
    )


class ImportRow(Schema):
    sheet: str
    row: int
    state: RowState
    day: date | None
    description: str
    amount_minor: int | None = None
    kind_text: str = Field(default="", description="What it would be saved as.")
    place_text: str = ""
    message: str = Field(default="", description="A problem, or something worth checking.")
    original: tuple[str, ...] = Field(default=(), description="The cells as they were.")
    transaction: TransactionInput | None = None
    entry: HealthEntryInput | None = None


class SheetCheck(Schema):
    """A total written in the workbook beside the same total of the rows read from it."""

    sheet: str
    name: str
    in_file: str
    read: str
    agrees: bool


class ImportPreview(Schema):
    """What an import would do. Nothing has been saved."""

    request: ImportRequest
    headers: tuple[str, ...] = Field(description="Of the original cells in each row.")
    rows: list[ImportRow]
    checks: list[SheetCheck] = Field(default_factory=list)
    remarks: list[str] = Field(default_factory=list)
    opening_balances: list[OpeningBalance] = Field(default_factory=list)
    opening_date: date | None = None

    def count(self, state: RowState) -> int:
        return sum(row.state is state for row in self.rows)


class ImportResult(Schema):
    added: int
    duplicates: int
    left_out: int = Field(description="Rows with problems.")
