from __future__ import annotations

from collections.abc import Iterator
from datetime import date, timedelta

import pytest
from PySide6.QtCore import QItemSelectionModel, QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QLabel, QWidget
from sqlalchemy.orm import Session, sessionmaker

from app.core.constants import (
    Justification,
    Necessity,
    PaymentMethod,
    SystemCategory,
    TransactionStatus,
    TransactionType,
)
from app.core.date_utils import DatePreset, DateRange
from app.core.money_utils import format_compact
from app.database.session import session_scope
from app.models import FinanceTransaction
from app.services.finance import FinanceServices
from app.services.health import HealthServices
from app.services.system import SystemServices
from app.ui.components.chart_widget import nice_ticks
from app.ui.components.data_table import HEADERS
from app.ui.dialogs.add_expense import AddExpenseDialog
from app.ui.dialogs.add_income import AddIncomeDialog
from app.ui.dialogs.add_transfer import AddTransferDialog
from app.ui.dialogs.entry_dialog import EntryDialog
from app.ui.main_window import MainWindow
from app.ui.navigation import Section
from app.ui.pages import transaction_page
from app.ui.pages.finance_page import FinancePage
from app.ui.theme_manager import ThemeManager
from tests.ledger import MARCH, Ledger
from tests.ui.windows import destroy

CTRL = Qt.KeyboardModifier.ControlModifier
SHIFT = Qt.KeyboardModifier.ShiftModifier


@pytest.fixture
def window(
    qt_app: QApplication, finance: FinanceServices, health: HealthServices, system: SystemServices
) -> Iterator[MainWindow]:
    window = MainWindow(ThemeManager(qt_app), finance, health, system)
    window.show()
    window.activateWindow()
    assert QTest.qWaitForWindowActive(window)
    yield window
    destroy(window)


@pytest.fixture
def page(window: MainWindow) -> FinancePage:
    """The Finance section, showing March 2026."""
    window.navigate_to(Section.FINANCE)
    window.finance_page.date_filter.set_custom(MARCH)
    return window.finance_page


def _open_dialog(window: MainWindow) -> EntryDialog:
    dialog = QApplication.activeModalWidget()
    assert isinstance(dialog, EntryDialog)
    return dialog


def _wait_until_active(dialog: QDialog) -> None:
    """Shortcuts reach a dialog only once Qt has made it the active window."""
    for _ in range(100):
        if QApplication.activeWindow() is dialog:
            return
        QTest.qWait(10)
    pytest.fail("The dialog never became active")


def _column(page: FinancePage, name: str) -> list[str]:
    model = page.transactions.model
    column = HEADERS.index(name)
    return [model.index(row, column).data() for row in range(model.rowCount())]


def _select(page: FinancePage, *rows: int) -> None:
    table = page.transactions.table
    table.clearSelection()
    flags = QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows
    for row in rows:
        table.selectionModel().select(page.transactions.model.index(row, 0), flags)


# --- Shortcuts ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("key", "kind"),
    [
        (Qt.Key.Key_E, AddExpenseDialog),
        (Qt.Key.Key_I, AddIncomeDialog),
        (Qt.Key.Key_T, AddTransferDialog),
    ],
)
def test_add_shortcuts_work_from_any_section(
    window: MainWindow, key: Qt.Key, kind: type[QDialog]
) -> None:
    assert window.current_section is Section.OVERVIEW
    QTest.keyClick(window, key, CTRL)
    dialog = _open_dialog(window)
    assert type(dialog) is kind
    QTest.keyClick(dialog, Qt.Key.Key_Escape)
    assert QApplication.activeModalWidget() is None
    assert window.current_section is Section.FINANCE


def test_ctrl_f_goes_to_the_search_box(window: MainWindow) -> None:
    QTest.keyClick(window, Qt.Key.Key_F, CTRL)
    assert window.finance_page.views.currentWidget() is window.finance_page.transactions
    assert window.focusWidget() is window.finance_page.transactions.search


def test_ctrl_s_saves_and_closes(
    page: FinancePage, finance: FinanceServices, ledger: Ledger
) -> None:
    dialog = page.add_expense()
    assert isinstance(dialog, AddExpenseDialog)
    _wait_until_active(dialog)
    QTest.keyClicks(dialog.amount, "1,299.50")
    dialog.category.set_value(ledger.category("Groceries"))
    dialog.date.set_day(date(2026, 3, 9))
    QTest.keyClick(dialog, Qt.Key.Key_S, CTRL)
    assert QApplication.activeModalWidget() is None
    (row,) = finance.transactions.search().rows
    assert (row.amount_minor, row.title) == (129_950, "Groceries")
    assert row.necessity is Necessity.ESSENTIAL
    assert page.dashboard.cards["expenditure"].value.text() == "₹ 1,299.50"
    assert page.toast.isVisible()


def test_escape_saves_nothing(page: FinancePage, finance: FinanceServices) -> None:
    dialog = page.add_expense()
    dialog.amount.setText("5")
    QTest.keyClick(dialog, Qt.Key.Key_Escape)
    assert finance.transactions.search().total_count == 0


def test_ctrl_z_and_the_undo_button(
    window: MainWindow, page: FinancePage, finance: FinanceServices, ledger: Ledger
) -> None:
    ledger.spend(100)
    ledger.spend(200)
    QTest.keyClick(window, Qt.Key.Key_Z, CTRL)
    assert finance.transactions.search().outflow_minor == 100
    page.toast.show_message("Deleted", can_undo=True)
    QTest.mouseClick(page.toast.undo_button, Qt.MouseButton.LeftButton)
    assert finance.transactions.search().total_count == 0
    page.undo()
    assert page.toast.message.text() == "There is nothing to undo"


# --- Dialogs --------------------------------------------------------------------------


def test_save_and_add_another_keeps_the_context(
    page: FinancePage, finance: FinanceServices, ledger: Ledger
) -> None:
    dialog = page.add_expense()
    assert isinstance(dialog, AddExpenseDialog)
    _wait_until_active(dialog)
    dialog.date.set_day(date(2026, 3, 9))
    dialog.place.set_place(ledger.icici, ledger.personal)
    dialog.category.set_value(ledger.category("Travel"))
    dialog.justification.set_value(Justification.UNWANTED)
    for amount in ("10", "20"):
        dialog.amount.setText(amount)
        dialog.merchant.setText("Shop")
        QTest.keyClick(dialog, Qt.Key.Key_S, CTRL | SHIFT)
        assert dialog.isVisible()
        assert dialog.amount.text() == dialog.merchant.text() == ""
        assert dialog.justification.value() is Justification.NEEDS_REVIEW
    rows = finance.transactions.search().rows
    assert [row.amount_minor for row in rows] == [2_000, 1_000]
    assert {(r.transaction_date, r.envelope_id, r.category_name) for r in rows} == {
        (date(2026, 3, 9), ledger.personal, "Travel")
    }
    dialog.reject()


@pytest.mark.parametrize("text", ["", "0", "abc", "-5", "1.234", "1e5"])
def test_bad_amounts_are_explained_in_the_dialog(
    page: FinancePage, finance: FinanceServices, ledger: Ledger, text: str
) -> None:
    dialog = page.add_expense()
    assert isinstance(dialog, AddExpenseDialog)
    dialog.category.set_value(ledger.category("Travel"))
    dialog.amount.setText(text)
    dialog.save.click()
    assert dialog.isVisible() and dialog.error.isVisible() and dialog.error.text()
    assert finance.transactions.search().total_count == 0
    dialog.reject()


def test_an_expense_needs_a_description_or_category(page: FinancePage) -> None:
    dialog = page.add_expense()
    dialog.amount.setText("5")
    dialog.save.click()
    assert "Title" in dialog.error.text()
    dialog.reject()


def test_necessity_follows_the_category_until_chosen(page: FinancePage, ledger: Ledger) -> None:
    dialog = page.add_expense()
    assert isinstance(dialog, AddExpenseDialog)
    dialog.category.set_value(ledger.category("Medical"))
    assert dialog.necessity.value() is Necessity.ESSENTIAL
    dialog.category.set_value(ledger.category("Travel"))
    assert dialog.necessity.value() is Necessity.NON_ESSENTIAL
    dialog.necessity.setFocus()
    QTest.keyClick(dialog.necessity, Qt.Key.Key_Up)
    assert dialog.necessity.value() is Necessity.ESSENTIAL
    dialog.category.set_value(ledger.category("Shopping"))
    assert dialog.necessity.value() is Necessity.ESSENTIAL
    dialog.reject()


def test_choosing_the_card_records_a_card_purchase(
    page: FinancePage, finance: FinanceServices, ledger: Ledger
) -> None:
    dialog = page.add_expense()
    assert isinstance(dialog, AddExpenseDialog)
    assert not dialog.card_hint.isVisible()
    dialog.place.set_place(ledger.card)
    assert dialog.card_hint.isVisible() and not dialog.payment_method.isEnabled()
    dialog.amount.setText("99")
    dialog.title.setText("Fuel")
    dialog.save.click()
    (row,) = finance.transactions.search().rows
    assert row.transaction_type is TransactionType.CREDIT_CARD_SPEND
    assert row.payment_method is PaymentMethod.CREDIT_CARD


def test_income_dialog_says_what_counts(
    page: FinancePage, finance: FinanceServices, ledger: Ledger
) -> None:
    dialog = page.add_income()
    assert isinstance(dialog, AddIncomeDialog)
    assert dialog.kind_hint.text() == "Counts as income"
    dialog.category.set_value(ledger.system(SystemCategory.REIMBURSEMENT))
    assert "does not count" in dialog.kind_hint.text()
    dialog.amount.setText("450")
    dialog.save.click()
    (row,) = finance.transactions.search().rows
    assert row.transaction_type is TransactionType.REFUND
    assert row.title == "Reimbursement"


def test_transfer_to_the_card_pays_the_bill(
    page: FinancePage, finance: FinanceServices, ledger: Ledger
) -> None:
    dialog = page.add_transfer()
    assert isinstance(dialog, AddTransferDialog)
    dialog.source.set_place(ledger.icici, ledger.personal)
    dialog.target.set_place(ledger.card)
    assert "card bill" in dialog.kind_hint.text()
    assert dialog.category.currentText() == "Credit Card Bill"
    dialog.amount.setText("2500")
    dialog.save.click()
    (row,) = finance.transactions.search().rows
    assert row.transaction_type is TransactionType.CARD_SETTLEMENT
    assert row.envelope_id == ledger.personal


def test_transfer_to_the_same_place_is_refused(page: FinancePage, ledger: Ledger) -> None:
    dialog = page.add_transfer()
    assert isinstance(dialog, AddTransferDialog)
    dialog.target.set_place(ledger.icici)
    dialog.amount.setText("1")
    dialog.save.click()
    assert "two different places" in dialog.error.text()
    dialog.reject()


def test_saving_an_unchanged_edit_changes_nothing(
    page: FinancePage, finance: FinanceServices, ledger: Ledger, factory: sessionmaker[Session]
) -> None:
    """Every field must survive a round trip through its dialog."""
    pending = ledger.spend(
        29_950,
        title="Milk",
        merchant="Shop",
        notes="two\nlines",
        category_id=ledger.category("Travel"),
        necessity=Necessity.ESSENTIAL,
        justification=Justification.UNWANTED,
        envelope_id=ledger.savings,
        payment_method=PaymentMethod.UPI,
        status=TransactionStatus.PENDING,
        repeats_monthly=True,
    )
    skipped = ledger.spend(0, title="Not due", status=TransactionStatus.SKIPPED)
    refund = ledger.receive(500, SystemCategory.ALLOWANCE_RECEIVED, merchant="Someone")
    allowance = ledger.move(
        700,
        ledger.icici,
        ledger.icici,
        from_envelope_id=ledger.family,
        to_envelope_id=ledger.savings,
        category_id=ledger.system(SystemCategory.ALLOWANCE_TRANSFER),
    )
    uncategorised = ledger.move(900, ledger.sbi, ledger.canara)
    with session_scope(factory) as session:
        session.get_one(FinanceTransaction, uncategorised.id).category_id = None
    for entry in (pending, skipped, refund, allowance):
        dialog = page.edit_transaction(entry.id)
        assert dialog is not None
        dialog.save.click()
        assert not dialog.isVisible(), dialog.error.text()
        assert finance.transactions.get(entry.id) == entry


def test_opening_balances(page: FinancePage, finance: FinanceServices, ledger: Ledger) -> None:
    dialog = page.edit_opening_balances()
    dialog.as_of.set_day(MARCH.start)
    dialog.fields[ledger.icici, ledger.family][0].setText("1,00,000")
    dialog.fields[ledger.card, None][0].setText("2500")
    dialog.save()
    summary = finance.cashflow.summary(MARCH)
    assert summary.total_balance_minor == 10_000_000
    assert summary.available_balance_minor == 9_750_000
    again = page.edit_opening_balances()
    assert again.fields[ledger.card, None][0].text() == "2500.00"
    assert again.as_of.day() == MARCH.start
    again.reject()


# --- Dashboard ------------------------------------------------------------------------


def test_empty_dashboard_shows_not_available(page: FinancePage) -> None:
    cards = page.dashboard.cards
    assert len(cards) == 9
    assert cards["savings_rate"].value.text() == "N/A"
    assert cards["income"].value.text() == "₹ 0.00"
    dashboard = page.dashboard
    for chart in (
        dashboard.income_expenses,
        dashboard.necessity,
        dashboard.trend,
        dashboard.categories,
    ):
        assert chart.is_empty


def test_dashboard_figures(page: FinancePage, ledger: Ledger) -> None:
    ledger.receive(100_000)
    ledger.spend(150_000, category_id=ledger.category("Travel"))
    page.refresh()
    cards = page.dashboard.cards
    assert cards["savings"].value.text() == "-₹ 500.00"
    assert cards["savings"].value.property("negative") is True
    assert cards["savings_rate"].value.text() == "-50.0%"
    assert not page.dashboard.income_expenses.is_empty
    assert page.dashboard.categories.rows == [("Travel", 150_000)]
    page.date_filter.set_custom(DateRange(date(2026, 4, 1), date(2026, 4, 30)))
    assert cards["income"].value.text() == "₹ 0.00"
    assert page.dashboard.income_expenses.is_empty


def test_charts_survive_a_theme_change_and_every_preset(
    window: MainWindow, page: FinancePage, ledger: Ledger
) -> None:
    ledger.spend(150_000, on=date.today())
    for preset in DatePreset:
        page.date_filter.preset.set_value(preset)
        window.sidebar.theme_button.click()
        QApplication.processEvents()


def test_chart_tooltip_uses_exact_figures(page: FinancePage, ledger: Ledger) -> None:
    ledger.spend(150_001, on=date(2026, 3, 10))
    page.refresh()
    QApplication.processEvents()
    trend = page.dashboard.trend
    view = trend.view
    x = view.chart().mapToPosition(QPointF(9, 0), view.chart().series()[0]).x()
    assert view.index_at(x) == 9
    assert view.describe(9) == "10 Mar 2026\nSpent: ₹ 1,500.01"


def test_long_category_lists_are_folded(page: FinancePage) -> None:
    chart = page.dashboard.categories
    chart.set_rows([(f"C{n}", 100) for n in range(12)])
    assert len(chart.rows) == 8
    assert chart.rows[-1] == ("5 others", 500)


@pytest.mark.parametrize("highest", [1, 99, 100, 101, 29_950, 6_000_000, 10**14])
def test_axis_ticks_cover_the_data(highest: int) -> None:
    ticks = nice_ticks(highest)
    assert ticks[0] == 0 and ticks[-1] >= highest and 2 <= len(ticks) <= 6
    assert len({format_compact(tick) for tick in ticks}) == len(ticks)


@pytest.mark.parametrize(
    ("minor", "text"),
    [
        (0, "₹ 0"),
        (95_000, "₹ 950"),
        (1_250_000, "₹ 12.5K"),
        (30_000_000, "₹ 3L"),
        (1_200_000_000, "₹ 1.2Cr"),
    ],
)
def test_compact_amounts(minor: int, text: str) -> None:
    assert format_compact(minor) == text


# --- Transaction list -----------------------------------------------------------------


@pytest.fixture
def listing(page: FinancePage, ledger: Ledger) -> FinancePage:
    ledger.receive(500_000, title="Salary", on=date(2026, 3, 1))
    ledger.spend(1_000, title="Milk", merchant="Dairy", on=date(2026, 3, 2))
    ledger.spend(2_000, title="Bread", on=date(2026, 3, 3))
    ledger.move(3_000, ledger.icici, ledger.sbi, title="To SBI", on=date(2026, 3, 4))
    ledger.spend(9_000, title="April", on=date(2026, 4, 1))
    page.show_view(1)
    return page


def test_inflow_and_outflow_have_their_own_columns(listing: FinancePage, ledger: Ledger) -> None:
    assert _column(listing, "Description") == ["To SBI", "Bread", "Milk", "Salary"]
    assert _column(listing, "Inflow") == ["", "", "", "₹ 5,000.00"]
    assert _column(listing, "Outflow") == ["", "₹ 20.00", "₹ 10.00", ""]
    assert _column(listing, "Transfer") == ["₹ 30.00", "", "", ""]
    listing.transactions.place.set_place(ledger.sbi)
    assert _column(listing, "Inflow") == ["₹ 30.00"]


def test_filter_bar(listing: FinancePage) -> None:
    view = listing.transactions
    QTest.keyClicks(view.search, "dairy")
    QTest.qWait(transaction_page.TYPING_PAUSE_MS + 100)
    assert _column(listing, "Description") == ["Milk"]
    view.clear_filters()
    assert view.model.rowCount() == 4
    view.type.set_value(TransactionType.EXPENSE)
    assert _column(listing, "Description") == ["Bread", "Milk"]
    view.minimum.setText("15")
    view.reload()
    assert _column(listing, "Description") == ["Bread"]
    view.maximum.setText("5")
    view.reload()
    assert "Minimum" in view.error.text() and view.error.isVisible()
    view.clear_filters()
    assert not view.error.isVisible()
    view.search.setText("nothing like this")
    view.reload()
    assert view.empty.isVisible()


def test_rows_load_as_needed(
    page: FinancePage, ledger: Ledger, factory: sessionmaker[Session]
) -> None:
    with session_scope(factory) as session:
        for number in range(250):
            session.add(
                FinanceTransaction(
                    transaction_date=MARCH.start + timedelta(days=number % 31),
                    transaction_type=TransactionType.EXPENSE,
                    amount_minor=100,
                    title=f"Entry {number}",
                    account_id=ledger.icici,
                )
            )
    page.show_view(1)
    view = page.transactions
    assert view.model.rowCount() == 100
    assert "Showing 100 of 250" in view.totals.text()
    assert "Outflow ₹ 250.00" in view.totals.text()
    for _ in range(4):
        view.table.scrollToBottom()
        QApplication.processEvents()
    assert view.model.rowCount() == 250
    assert len(set(_column(page, "Description"))) == 250


def test_bulk_classification(
    listing: FinancePage, finance: FinanceServices, ledger: Ledger
) -> None:
    view = listing.transactions
    assert not view.bulk_bar.isVisible()
    _select(listing, 1, 2)
    assert view.selection_label.text() == "2 selected"
    assert not view.edit_button.isEnabled()
    view.bulk_category.set_value(ledger.category("Groceries"))
    view.bulk_justification.set_value(Justification.JUSTIFIED)
    view.apply_button.click()
    changed = finance.transactions.search().rows[1:]
    rows = [r for r in changed if r.title in ("Milk", "Bread")]
    assert {(r.category_name, r.justification) for r in rows} == {
        ("Groceries", Justification.JUSTIFIED)
    }
    assert listing.toast.message.text() == "Updated 2 transactions"


def test_mixed_selection_offers_no_category(listing: FinancePage) -> None:
    _select(listing, 0, 1)
    view = listing.transactions
    assert not view.bulk_category.isEnabled()
    assert not view.bulk_necessity.isEnabled()
    view.apply_button.click()
    assert "Choose a category" in view.error.text()


def test_delete_needs_a_yes(
    listing: FinancePage, finance: FinanceServices, monkeypatch: pytest.MonkeyPatch
) -> None:
    answers = iter([False, True])
    questions: list[str] = []

    def answer(_parent: QWidget, question: str, _action: str) -> bool:
        questions.append(question)
        return next(answers)

    monkeypatch.setattr(transaction_page, "confirm", answer)
    _select(listing, 2)
    listing.transactions.delete_button.click()
    assert finance.transactions.search().total_count == 5
    listing.transactions.table.setFocus()
    QTest.keyClick(listing.transactions.table, Qt.Key.Key_Delete)
    assert questions == ["Delete “Milk” (₹ 10.00)?"] * 2
    assert "Milk" not in _column(listing, "Description")
    listing.undo()
    assert "Milk" in _column(listing, "Description")


def test_enter_edits_the_selected_row(window: MainWindow, listing: FinancePage) -> None:
    _select(listing, 3)
    listing.transactions.table.setFocus()
    QTest.keyClick(listing.transactions.table, Qt.Key.Key_Return)
    dialog = _open_dialog(window)
    assert isinstance(dialog, AddIncomeDialog)
    assert dialog.windowTitle() == "Edit income"
    assert not dialog.save_another.isVisible()
    dialog.amount.setText("6000")
    dialog.save.click()
    assert _column(listing, "Inflow")[-1] == "₹ 6,000.00"


# --- Period picker --------------------------------------------------------------------


def test_custom_dates_always_form_a_valid_range(page: FinancePage) -> None:
    picker = page.date_filter
    picker.start.set_day(date(2026, 6, 10))
    assert picker.period() == DateRange(date(2026, 6, 10), date(2026, 6, 10))
    picker.end.set_day(date(2026, 1, 5))
    assert picker.period() == DateRange(date(2026, 1, 5), date(2026, 1, 5))


def test_period_is_shared_by_both_views(listing: FinancePage) -> None:
    listing.date_filter.set_custom(DateRange(date(2026, 4, 1), date(2026, 4, 30)))
    assert _column(listing, "Description") == ["April"]
    listing.show_view(0)
    assert listing.dashboard.cards["expenditure"].value.text() == "₹ 90.00"


def test_page_title_is_unchanged(page: FinancePage) -> None:
    title = page.findChild(QLabel, "pageTitle")
    assert isinstance(title, QLabel) and title.text() == "Finance"
