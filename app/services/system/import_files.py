"""Reading spreadsheets and CSV files into plain grids, and cells into dates and amounts."""

from __future__ import annotations

import csv
import io
import re
import zipfile
from dataclasses import dataclass
from datetime import date, datetime, time
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException

from app.core.exceptions import ImportFileError, ValidationError
from app.core.money_utils import to_minor

MAX_FILE_BYTES = 25_000_000
MAX_ROWS = 50_000
_HEADER_SEARCH_ROWS = 25
EXCEL_SUFFIXES = (".xlsx", ".xlsm")
# Stands for a formula whose result was never saved in the file.
UNCALCULATED = "#NOT CALCULATED"
_DATE_FORMATS_DAY_FIRST = ("%d/%m/%Y", "%d/%m/%y")
_DATE_FORMATS_MONTH_FIRST = ("%m/%d/%Y", "%m/%d/%y")
_NAMED_MONTH_FORMATS = ("%d/%b/%Y", "%d/%B/%Y", "%d/%b/%y", "%b/%d/%Y", "%B/%d/%Y")


@dataclass(frozen=True, slots=True)
class Grid:
    """One sheet. Rows and columns count from 0 here, and from 1 in messages."""

    name: str
    rows: list[tuple[Any, ...]]

    def at(self, row: int, column: int) -> Any:
        if 0 <= row < len(self.rows) and 0 <= column < len(self.rows[row]):
            return self.rows[row][column]
        return None


def read_grids(path: Path) -> list[Grid]:
    """Every sheet of a workbook, or the one table of a CSV file."""
    try:
        size = path.stat().st_size
        if size > MAX_FILE_BYTES:
            raise ImportFileError(f"{path.name} is larger than {MAX_FILE_BYTES // 1_000_000} MB")
        if path.suffix.lower() in EXCEL_SUFFIXES:
            grids = _read_workbook(path)
        elif path.suffix.lower() in (".csv", ".tsv", ".txt"):
            grids = [Grid(path.stem, _read_csv(path))]
        else:
            raise ImportFileError("Choose an .xlsx or .csv file. Save an old .xls file as .xlsx")
    except OSError as exc:
        raise ImportFileError(f"Could not read {path.name}: {exc.strerror or exc}") from exc
    if not any(grid.rows for grid in grids):
        raise ImportFileError(f"{path.name} is empty")
    return grids


def _read_workbook(path: Path) -> list[Grid]:
    try:
        with path.open("rb") as file:
            content = file.read()
        values = load_workbook(io.BytesIO(content), data_only=True, read_only=True)
        formulas = load_workbook(io.BytesIO(content), read_only=True)
        grids = []
        for sheet in values.worksheets:
            rows: list[tuple[Any, ...]] = []
            source = formulas[sheet.title].iter_rows(values_only=True)
            for shown, written in zip(sheet.iter_rows(values_only=True), source, strict=False):
                if len(rows) >= MAX_ROWS:
                    raise ImportFileError(f"“{sheet.title}” has more than {MAX_ROWS:,} rows")
                rows.append(
                    tuple(
                        UNCALCULATED
                        if value is None and isinstance(formula, str) and formula.startswith("=")
                        else value
                        for value, formula in zip(shown, written, strict=False)
                    )
                )
            while rows and all(value is None for value in rows[-1]):
                rows.pop()
            grids.append(Grid(sheet.title, rows))
        return grids
    except (InvalidFileException, zipfile.BadZipFile, KeyError, ValueError, TypeError) as exc:
        raise ImportFileError(
            f"{path.name} is not a readable Excel workbook. It may be damaged or have a password"
        ) from exc


def _read_csv(path: Path) -> list[tuple[Any, ...]]:
    raw = path.read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp1252", errors="replace")
    try:
        dialect: Any = csv.Sniffer().sniff(text[:8_000], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    try:
        rows = [
            tuple(_csv_cell(cell) for cell in row)
            for row in csv.reader(io.StringIO(text, newline=""), delimiter=dialect.delimiter)
        ]
    except csv.Error as exc:
        raise ImportFileError(f"{path.name} is not a readable CSV file: {exc}") from exc
    if len(rows) > MAX_ROWS:
        raise ImportFileError(f"{path.name} has more than {MAX_ROWS:,} rows")
    return rows


def _csv_cell(text: str) -> str | None:
    text = text.strip()
    # The export puts an apostrophe before text that a spreadsheet would run as a formula.
    if len(text) > 1 and text[0] == "'" and text[1] in "=+-@":
        text = text[1:]
    return text or None


# --- Cells ----------------------------------------------------------------------------


def words(value: Any) -> str:
    """Text for comparing headings: lower case, without punctuation or doubled spaces."""
    if not isinstance(value, str):
        return ""
    return " ".join(re.findall(r"[^\W_]+", value.casefold()))


def shown(value: Any) -> str:
    """A cell as the person would recognise it."""
    if value is None:
        return ""
    if isinstance(value, datetime):
        value = value.date() if value.time() == time(0) else value
    if isinstance(value, float):
        return f"{Decimal(repr(value)).normalize():f}"
    return str(value).strip()


def is_number(value: Any) -> bool:
    return isinstance(value, (int, float, Decimal)) and not isinstance(value, bool)


def read_date(value: Any, *, day_first: bool = True) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str) and value.strip():
        text = value.strip()
        try:
            return datetime.fromisoformat(text).date()
        except ValueError:
            pass
        text = re.sub(r"[\s.,\-/]+", "/", text)
        numeric = _DATE_FORMATS_DAY_FIRST if day_first else _DATE_FORMATS_MONTH_FIRST
        for pattern in (*numeric, *_NAMED_MONTH_FORMATS):
            try:
                return datetime.strptime(text, pattern).date()
            except ValueError:
                continue
        raise ValidationError(f"“{value}” is not a date", field="date")
    raise ValidationError("The date is missing", field="date")


def read_amount(value: Any) -> int | None:
    """Paise, possibly negative. Blank is ``None``. Brackets and Dr mean negative."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if value == UNCALCULATED:
        raise ValidationError(
            "The amount is a formula without a saved result. Open the file in Excel and save it"
        )
    if isinstance(value, bool):
        raise ValidationError(f"“{value}” is not an amount")
    if isinstance(value, (int, float, Decimal)):
        # The shortest text of a float is what was typed: 470.82, not 470.8199999.
        return to_minor(
            Decimal(repr(value) if isinstance(value, float) else value), rounding=ROUND_HALF_UP
        )
    text = re.sub(r"(?i)\b(rs\.?|inr)\s*", "", str(value)).strip()
    negative = False
    if match := re.fullmatch(r"\((.*)\)", text):
        text, negative = match[1], True
    if match := re.fullmatch(r"(?i)(.*?)\s*(cr|dr)\.?", text):
        text, negative = match[1], match[2].lower() == "dr"
    amount = to_minor(text, rounding=ROUND_HALF_UP)
    return -amount if negative else amount


def read_number(value: Any) -> float:
    if value == UNCALCULATED:
        raise ValidationError("holds a formula without a saved result")
    if is_number(value):
        return float(value)
    try:
        return float(Decimal(str(value).replace(",", "").strip()))
    except (InvalidOperation, ValueError) as exc:
        raise ValidationError(f"“{value}” is not a number") from exc


def find_header(grid: Grid, known: set[str]) -> int:
    """The row that looks most like headings: many known names, then many texts."""
    best, best_score = 0, (-1, -1)
    for index, row in enumerate(grid.rows[:_HEADER_SEARCH_ROWS]):
        texts = [words(value) for value in row if isinstance(value, str) and words(value)]
        score = (len({text for text in texts if text in known}), len(texts))
        if score[0] and score > best_score or (best_score[0] <= 0 and score > best_score):
            best, best_score = index, score
    return best
