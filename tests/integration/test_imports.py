"""Importing the datasheets and plain tables, from preview to saved entries."""

from __future__ import annotations

import csv
from datetime import date
from pathlib import Path

import pytest

from app.core.constants import ImportKind, ReportKind, RowState, TransactionType
from app.core.date_utils import DateRange
from app.core.exceptions import ImportFileError, ValidationError
from app.schemas.finance import TransactionFilter, TransactionRead
from app.schemas.imports import ImportPreview, ImportRequest
from app.schemas.reports import ReportOptions
from app.services.health import HealthServices
from app.services.reports.csv_exporter import CSVExportService
from app.services.system import SystemServices, import_service
from tests.ledger import MARCH, Ledger
from tests.wellness import log
from tests.workbooks import csv_file, finance_workbook, health_workbook

TODAY = date(2026, 12, 31)


def rows(ledger: Ledger) -> list[TransactionRead]:
    return ledger.services.transactions.search(TransactionFilter(), limit=1_000).rows


def preview_table(system: SystemServices, path: Path, **choices: object) -> ImportPreview:
    imports = system.imports
    layout = imports.inspect(path)
    sheet = layout.sheets[0]
    request = ImportRequest(
        path=path,
        kind=layout.suggested,
        sheet=sheet.name,
        header_row=sheet.header_row,
        mapping=imports.suggest_mapping(layout.suggested, sheet.headers),
        **choices,
    )
    return imports.preview(request, today=TODAY)


def preview_book(system: SystemServices, path: Path, **choices: object) -> ImportPreview:
    kind = system.imports.inspect(path).suggested
    return system.imports.preview(ImportRequest(path=path, kind=kind, **choices), today=TODAY)


# --- The finance datasheet ------------------------------------------------------------


def test_finance_datasheet_is_read_into_entries(
    system: SystemServices, ledger: Ledger, tmp_path: Path
) -> None:
    path = finance_workbook(tmp_path / "money.xlsx")
    assert system.imports.inspect(path).suggested is ImportKind.FINANCE_DATASHEET
    preview = preview_book(system, path)
    assert preview.count(RowState.ERROR) == 0
    assert preview.count(RowState.IGNORED) == 1  # The gym's zero.
    assert preview.checks
    assert all(check.agrees for check in preview.checks)
    assert rows(ledger) == []  # A preview saves nothing.

    result = system.imports.commit(preview, today=TODAY)
    saved = rows(ledger)
    assert result.added == len(saved) == preview.count(RowState.NEW)
    found = {(r.title, r.transaction_type, r.amount_minor, r.transaction_date) for r in saved}
    assert ("House Rent", TransactionType.EXPENSE, 250_050, date(2026, 1, 2)) in found
    assert ("Headphones", TransactionType.CREDIT_CARD_SPEND, 45_000, date(2026, 1, 7)) in found
    salary = [r for r in saved if r.transaction_type is TransactionType.INCOME]
    assert sum(r.amount_minor for r in salary) == 1_000_000
    assert {r.envelope_id for r in salary} == {ledger.family, ledger.personal, ledger.savings}


def test_both_sides_of_a_transfer_become_one_entry(
    system: SystemServices, ledger: Ledger, tmp_path: Path
) -> None:
    system.imports.commit(preview_book(system, finance_workbook(tmp_path / "m.xlsx")))
    (moved,) = [r for r in rows(ledger) if r.transaction_type is TransactionType.TRANSFER]
    assert (moved.account_id, moved.envelope_id) == (ledger.icici, ledger.savings)
    assert (moved.to_account_id, moved.amount_minor) == (ledger.sbi, 100_000)


def test_unexplained_credit_is_kept_out_of_income(system: SystemServices, tmp_path: Path) -> None:
    preview = preview_book(system, finance_workbook(tmp_path / "m.xlsx"))
    (credit,) = [r for r in preview.rows if r.amount_minor == 8_000]
    assert credit.transaction is not None
    assert credit.transaction.transaction_type is TransactionType.REFUND
    assert "kept out of income" in credit.message


def test_opening_balances_come_from_the_first_month_only_if_none_are_set(
    system: SystemServices, ledger: Ledger, tmp_path: Path
) -> None:
    path = finance_workbook(tmp_path / "m.xlsx")
    assert preview_book(system, path, set_opening_balances=False).opening_balances == []
    system.imports.commit(preview_book(system, path))
    assert ledger.account("SBI Bank").opening_balance_minor == 70_000
    assert preview_book(system, path).opening_balances == []


def test_importing_the_same_file_again_adds_nothing(
    system: SystemServices, ledger: Ledger, tmp_path: Path
) -> None:
    path = finance_workbook(tmp_path / "m.xlsx")
    first = system.imports.commit(preview_book(system, path))
    again = preview_book(system, path)
    assert again.count(RowState.NEW) == 0
    assert again.count(RowState.DUPLICATE) == first.added
    with pytest.raises(ValidationError, match="nothing new"):
        system.imports.commit(again)
    assert len(rows(ledger)) == first.added


def test_unreadable_amount_is_a_problem_row_and_its_total_differs(
    system: SystemServices, tmp_path: Path
) -> None:
    preview = preview_book(system, finance_workbook(tmp_path / "m.xlsx", bad_amount=True))
    (wrong,) = [row for row in preview.rows if row.state is RowState.ERROR]
    assert (wrong.sheet, wrong.description) == ("Jan - 2026", "Bike Petrol")
    target = tmp_path / "problems.csv"
    assert system.imports.save_problems(preview, target) == 1
    with target.open(encoding="utf-8-sig", newline="") as file:
        _header, line = csv.reader(file)
    assert line[:2] == ["Jan - 2026", str(wrong.row)]
    assert line[2] == wrong.message
    assert "abc" in line


# --- The health datasheet -------------------------------------------------------------


def test_health_datasheet(system: SystemServices, health: HealthServices, tmp_path: Path) -> None:
    path = health_workbook(tmp_path / "health.xlsx")
    assert system.imports.inspect(path).suggested is ImportKind.HEALTH_DATASHEET
    preview = preview_book(system, path)
    # The summary below the records and the empty prepared date are not rows.
    assert [row.state for row in preview.rows] == [
        RowState.NEW,
        RowState.ERROR,
        RowState.NEW,
        RowState.NEW,
    ]
    assert "Ideas" in " ".join(preview.remarks)
    assert system.imports.commit(preview, today=TODAY).added == 3
    january = DateRange(date(2026, 1, 1), date(2026, 1, 31))
    entries = {e.entry_date.day: e for e in health.entries.entries(january)}
    assert sorted(entries) == [5, 7, 8]
    assert entries[5].notes == "Good day"
    assert "sleep_hrs" not in entries[7].values or entries[7].values["sleep_hrs"] is None
    assert preview_book(system, path).count(RowState.DUPLICATE) == 3


def test_a_day_already_logged_is_not_overwritten(
    system: SystemServices, health: HealthServices, tmp_path: Path
) -> None:
    log(health, 5, month=1, steps=1234)
    system.imports.commit(preview_book(system, health_workbook(tmp_path / "h.xlsx")), today=TODAY)
    day = DateRange(date(2026, 1, 5), date(2026, 1, 5))
    assert health.entries.entries(day)[0].values["steps"] == 1234


# --- Plain tables ---------------------------------------------------------------------


def test_statement_with_a_title_above_its_headings(
    system: SystemServices, ledger: Ledger, tmp_path: Path
) -> None:
    path = csv_file(
        tmp_path / "statement.csv",
        "My bank,,,",
        "Txn Date,Narration,Withdrawal,Deposit",
        '02/03/2026,Supermarket,"1,450.50",',
        "03/03/2026,Salary,,5000",
        "31/02/2026,Pharmacy,240,",
        "07/03/2026,Bookshop,abc,",
        "08/03/2026,Nothing due,0,",
    )
    preview = preview_table(system, path, account_id=ledger.sbi)
    assert preview.request.header_row == 2
    assert [row.state for row in preview.rows] == [
        RowState.NEW,
        RowState.NEW,
        RowState.ERROR,
        RowState.ERROR,
        RowState.IGNORED,
    ]
    assert "not a date" in preview.rows[2].message
    assert preview.rows[3].row == 6
    result = system.imports.commit(preview)
    assert (result.added, result.left_out) == (2, 2)
    amounts = {r.transaction_type: (r.amount_minor, r.account_id) for r in rows(ledger)}
    assert amounts == {
        TransactionType.EXPENSE: (145_050, ledger.sbi),
        TransactionType.INCOME: (500_000, ledger.sbi),
    }


def test_day_or_month_first(system: SystemServices, ledger: Ledger, tmp_path: Path) -> None:
    path = csv_file(tmp_path / "a.csv", "Date,Description,Amount", "03/04/2026,Tea,10")
    for day_first, expected in ((True, date(2026, 4, 3)), (False, date(2026, 3, 4))):
        preview = preview_table(system, path, account_id=ledger.cash, day_first=day_first)
        assert preview.rows[0].day == expected


def test_two_equal_purchases_are_both_imported_once(
    system: SystemServices, ledger: Ledger, tmp_path: Path
) -> None:
    line = "2026-03-05,Tea,10"
    path = csv_file(tmp_path / "a.csv", "Date,Description,Amount", line, line)
    preview = preview_table(system, path, account_id=ledger.cash)
    assert preview.count(RowState.NEW) == 2
    assert "Same as row 2" in preview.rows[1].message
    system.imports.commit(preview)
    assert preview_table(system, path, account_id=ledger.cash).count(RowState.DUPLICATE) == 2


def test_rows_need_an_account(system: SystemServices, tmp_path: Path) -> None:
    path = csv_file(tmp_path / "a.csv", "Date,Description,Amount", "2026-03-05,Tea,10")
    (row,) = preview_table(system, path).rows
    assert row.state is RowState.ERROR
    assert "no account" in row.message


def test_mapping_needs_a_date_and_an_amount(system: SystemServices, tmp_path: Path) -> None:
    path = csv_file(tmp_path / "a.csv", "Date,Description,Amount", "2026-03-05,Tea,10")
    for mapping, problem in (({"amount": 2}, "date"), ({"date": 0}, "amount")):
        request = ImportRequest(path=path, kind=ImportKind.FINANCE_TABLE, mapping=mapping)
        with pytest.raises(ValidationError, match=problem):
            system.imports.preview(request)


def test_a_failure_half_way_saves_nothing(
    system: SystemServices, ledger: Ledger, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = csv_file(
        tmp_path / "a.csv",
        "Date,Description,Amount",
        *(f"2026-03-{day:02d},Tea {day},10" for day in range(1, 11)),
    )
    preview = preview_table(system, path, account_id=ledger.cash)
    real, calls = import_service.insert_transaction, []

    def fails_on_the_eighth(session: object, data: object) -> object:
        calls.append(data)
        if len(calls) == 8:
            raise ValidationError("made to fail")
        return real(session, data)  # type: ignore[arg-type]

    monkeypatch.setattr(import_service, "insert_transaction", fails_on_the_eighth)
    with pytest.raises(ImportFileError, match="Nothing was imported. a, row 9: made to fail"):
        system.imports.commit(preview)
    assert len(calls) == 8
    assert rows(ledger) == []
    assert system.settings.audit_log(entity_type="finance_transactions").total_count == 0


def test_an_entry_saved_after_the_preview_is_not_repeated(
    system: SystemServices, ledger: Ledger, tmp_path: Path
) -> None:
    path = csv_file(
        tmp_path / "a.csv", "Date,Description,Amount", "2026-03-05,Tea,10", "2026-03-06,Bun,10"
    )
    preview = preview_table(system, path, account_id=ledger.cash)
    ledger.spend(1_000, on=date(2026, 3, 5), account=ledger.cash, title="tea")
    result = system.imports.commit(preview)
    assert (result.added, result.duplicates) == (1, 1)
    assert len(rows(ledger)) == 2


def test_finance_csv_report_can_be_imported_again(
    system: SystemServices, ledger: Ledger, tmp_path: Path
) -> None:
    ledger.receive(50_000_00, envelope_id=ledger.family)
    ledger.spend(1_299, envelope_id=ledger.personal, title="=1+1", notes="Two\nlines", tags=("a",))
    ledger.spend(2_500, account=ledger.card, title="Card buy")
    ledger.move(1_000_00, ledger.icici, ledger.sbi)
    path = tmp_path / "back.csv"
    options = ReportOptions(kind=ReportKind.FINANCE, period=MARCH)
    CSVExportService().write(system.reports.build(options), path)
    preview = preview_table(system, path)
    assert preview.count(RowState.DUPLICATE) == len(preview.rows) == 4


@pytest.mark.parametrize(
    ("name", "content", "problem"),
    [
        ("a.xlsx", b"not a workbook", "not a readable Excel workbook"),
        ("a.csv", b"", "is empty"),
        ("a.pdf", b"x", "Choose an .xlsx or .csv"),
    ],
)
def test_unreadable_files(
    system: SystemServices, tmp_path: Path, name: str, content: bytes, problem: str
) -> None:
    (tmp_path / name).write_bytes(content)
    with pytest.raises(ImportFileError, match=problem):
        system.imports.inspect(tmp_path / name)
    with pytest.raises(ImportFileError, match="Could not read"):
        system.imports.inspect(tmp_path / "missing.csv")
