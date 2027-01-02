"""Small workbooks laid out like the user's datasheets. Every name and amount is invented."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from openpyxl import Workbook

_BLOCKS = {"family": 2, "personal": 5, "savings": 8, "sbi": 11, "canara": 14}


def finance_workbook(path: Path, *, bad_amount: bool = False) -> Path:
    """January and February. ``None`` in the date column takes the date above it."""
    book = Workbook()
    book.remove(book.active)
    _month(
        book,
        "Jan - 2026",
        [
            (
                1,
                {
                    "family": (5000, None, None),
                    "personal": (3000, None, None),
                    "savings": (2000, None, None),
                },
            ),
            (2, {"family": (None, 2500.5, "House Rent"), "sbi": (1000, None, "From ICICI")}),
            (None, {"savings": (None, 1000, "To SBI")}),
            (5, {"personal": (None, "abc" if bad_amount else 120, "Bike Petrol")}),
            (5, {"personal": (None, 0, "Gym")}),
        ],
        salary=10000,
        opening={"sbi": 700},
        card=[(7, 450, "Headphones")],
    )
    _month(
        book,
        "Feb - 2026",
        [(3, {"family": (None, 300, "Supermarket"), "canara": (80, None, None)})],
        salary=None,
    )
    book.create_sheet("Ideas")["A1"] = "Not a month"
    book.save(path)
    return path


def _month(book, name, rows, *, salary, opening=None, card=()) -> None:  # type: ignore[no-untyped-def]
    sheet = book.create_sheet(name)
    month = datetime.strptime(name, "%b - %Y")
    if salary:
        sheet["A1"], sheet["B1"] = "Salary", salary
    sheet["B2"], sheet["K2"], sheet["N2"] = "ICICI Bank Account", "SBI Bank", "Canara Bank"
    sheet["A3"] = "Date"
    sheet["B3"], sheet["E3"], sheet["H3"] = "Family Expenses", "Personal Expenses", "Savings"
    for key, amount in (opening or {}).items():
        sheet.cell(3, _BLOCKS[key], "Available :")
        sheet.cell(3, _BLOCKS[key] + 1, amount)
    for column in _BLOCKS.values():
        for offset, heading in enumerate(("Credit", "Debit", "Description")):
            sheet.cell(4, column + offset, heading)
    sums = {column: [0.0, 0.0] for column in _BLOCKS.values()}
    row = 4
    for day, blocks in rows:
        row += 1
        if day is not None:
            sheet.cell(row, 1, month.replace(day=day))
        for key, (credit, debit, text) in blocks.items():
            column = _BLOCKS[key]
            for offset, value in enumerate((credit, debit, text)):
                sheet.cell(row, column + offset, value)
            sums[column][0] += credit or 0
            sums[column][1] += debit if isinstance(debit, (int, float)) else 0
    if card:
        sheet["R2"] = "Credit card"
    for offset, (day, amount, text) in enumerate(card):
        sheet.cell(5 + offset, 18, month.replace(day=day))
        sheet.cell(5 + offset, 19, amount)
        sheet.cell(5 + offset, 20, text)
    for column, (credit, debit) in sums.items():
        sheet.cell(row + 2, column, "Total Money Spend")
        sheet.cell(row + 2, column + 1, debit)
        sheet.cell(row + 3, column, "Balance Amount")
        sheet.cell(row + 3, column + 1, credit - debit)


def health_workbook(path: Path) -> Path:
    book = Workbook()
    first = book.active
    first.title = "Sheet1"
    first.append(["Date", "Weight (kg)", "Sleep (hrs)", "Steps", "Water (L)", "Notes"])
    first.append([datetime(2026, 1, 5), 70.5, 7, 8200, 2.5, "Good day"])
    first.append([datetime(2026, 1, 6), None, 6.5, "lots", 2, None])
    first.append([datetime(2026, 1, 7), 70.1, None, 5000, None, None])
    first.append([])
    first.append(["Metric", "Value", "Notes"])
    first.append(["Total Steps", 13200, ""])
    second = book.create_sheet("Sheet2")
    second.append(["Date", "Steps", "Water (L)"])
    second.append([datetime(2026, 1, 8), 9000, 3])
    second.append([datetime(2026, 1, 9), None, None])
    book.create_sheet("Ideas")["A1"] = "Walk more"
    book.save(path)
    return path


def csv_file(path: Path, *lines: str) -> Path:
    path.write_text("\n".join(lines), encoding="utf-8")
    return path
