"""Writes one plain table: every transaction, or every day's health entry.

The headings are ones the importer knows, so an export can be read back in.
"""

from __future__ import annotations

import csv
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

from app import labels
from app.core.money_utils import from_minor
from app.schemas.finance import TransactionRead
from app.schemas.reports import FinanceReport, HealthReport, ReportOptions
from app.services.reports.files import csv_text
from app.services.reports.tables import Column, Kind, Table, daily_table, make_table

_TRANSACTIONS: tuple[Column[TransactionRead], ...] = (
    Column("Date", Kind.DATE, lambda r: r.transaction_date),
    Column("Type", Kind.TEXT, lambda r: labels.TRANSACTION_TYPE[r.transaction_type]),
    Column("Description", Kind.TEXT, lambda r: r.title),
    Column("Amount", Kind.MONEY, lambda r: r.amount_minor),
    Column("Category", Kind.TEXT, lambda r: r.category_name or ""),
    Column("Payee", Kind.TEXT, lambda r: r.merchant or "", is_sensitive=True),
    Column("Account", Kind.TEXT, lambda r: r.account_name, is_sensitive=True),
    Column("Envelope", Kind.TEXT, lambda r: r.envelope_name or "", is_sensitive=True),
    Column("To account", Kind.TEXT, lambda r: r.to_account_name or "", is_sensitive=True),
    Column("To envelope", Kind.TEXT, lambda r: r.to_envelope_name or "", is_sensitive=True),
    Column(
        "Necessity", Kind.TEXT, lambda r: labels.NECESSITY[r.necessity] if r.is_spending else ""
    ),
    Column(
        "Review",
        Kind.TEXT,
        lambda r: labels.JUSTIFICATION[r.justification] if r.is_spending else "",
    ),
    Column(
        "Payment method",
        Kind.TEXT,
        lambda r: labels.PAYMENT_METHOD[r.payment_method] if r.payment_method else "",
        is_sensitive=True,
    ),
    Column("Tags", Kind.TEXT, lambda r: ", ".join(r.tags), is_sensitive=True),
    Column("Notes", Kind.TEXT, lambda r: r.notes or "", is_note=True),
)


def transaction_rows(rows: Iterable[TransactionRead], options: ReportOptions) -> Table:
    ordered = sorted(rows, key=lambda row: (row.transaction_date, row.id))
    return make_table("Transactions", _TRANSACTIONS, ordered, options)


class CSVExportService:
    def write(self, report: FinanceReport | HealthReport, path: Path) -> None:
        if isinstance(report, FinanceReport):
            everything = [*report.income, *report.credits, *report.expenses, *report.transfers]
            table = transaction_rows(everything, report.options)
        else:
            table = daily_table(report)
        write_csv(
            path,
            table.headers,
            (
                [_cell(value, kind) for value, kind in zip(row, table.kinds, strict=True)]
                for row in table.rows
            ),
        )


def _cell(value: Any, kind: Kind) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return csv_text(value)
    return str(from_minor(value)) if kind is Kind.MONEY else str(value)


def write_csv(path: Path, headers: Sequence[str], rows: Iterable[Sequence[str]]) -> None:
    # The signature makes Excel read the file as UTF-8.
    with path.open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(headers)
        writer.writerows(rows)
