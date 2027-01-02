from __future__ import annotations

from collections.abc import Iterator
from datetime import date

import pytest
from PySide6.QtWidgets import QApplication, QLabel, QWidget

from app.core.constants import (
    BudgetBucket,
    DueState,
    FinancialGoalType,
    Frequency,
    Justification,
    Necessity,
    PaymentMethod,
)
from app.schemas.planning import CommitmentInput, EssentialInput, GoalInput
from app.services.finance import FinanceServices
from app.services.health import HealthServices
from app.services.system import SystemServices
from app.ui.main_window import MainWindow
from app.ui.navigation import Section
from app.ui.pages import budget_page, planning_page
from app.ui.pages.finance_page import FinancePage
from app.ui.theme_manager import ThemeManager
from tests.ledger import MARCH, Ledger
from tests.ui.windows import destroy

DASHBOARD, TRANSACTIONS, ESSENTIALS, BUDGET, WASTE, GOALS = range(6)


@pytest.fixture
def page(
    qt_app: QApplication, finance: FinanceServices, health: HealthServices, system: SystemServices
) -> Iterator[FinancePage]:
    """The Finance section, showing March 2026."""
    window = MainWindow(ThemeManager(qt_app), finance, health, system)
    window.show()
    window.navigate_to(Section.FINANCE)
    window.finance_page.date_filter.set_custom(MARCH)
    window.finance_page.month_picker.set_month(MARCH.start)
    yield window.finance_page
    destroy(window)


def _agree(monkeypatch: pytest.MonkeyPatch, module: object, *answers: bool) -> list[str]:
    questions: list[str] = []
    replies = iter(answers)

    def confirm(_parent: QWidget, question: str, _action: str) -> bool:
        questions.append(question)
        return next(replies)

    monkeypatch.setattr(module, "confirm", confirm)
    return questions


def _texts(page: QWidget) -> set[str]:
    QApplication.processEvents()  # New labels become visible with the next layout.
    return {label.text() for label in page.findChildren(QLabel) if not label.isHidden()}


# --- The section ----------------------------------------------------------------------


def test_every_view_opens_empty_in_both_themes(page: FinancePage, qt_app: QApplication) -> None:
    window = page.window()
    assert isinstance(window, MainWindow)
    for view in range(6):
        page.show_view(view)
        window.sidebar.theme_button.click()
        QApplication.processEvents()
        assert page.month_picker.isVisible() is (view in (ESSENTIALS, BUDGET))
        assert page.date_filter.isVisible() is (view in (DASHBOARD, TRANSACTIONS, WASTE))
    assert not page.reminder.isVisible()


def test_month_picker_steps_across_a_year(page: FinancePage) -> None:
    picker = page.month_picker
    picker.set_month(date(2026, 1, 20))
    picker.back.click()
    assert (picker.month(), picker.label.text()) == (date(2025, 12, 1), "December 2025")
    picker.forward.click()
    assert picker.month() == date(2026, 1, 1)
    picker.today.click()
    assert picker.month() == date.today().replace(day=1)


def test_reminder_leads_to_the_month(page: FinancePage, finance: FinanceServices) -> None:
    today = date.today()
    finance.essentials.create(
        EssentialInput(
            name="Rent",
            expected_amount_minor=100,
            start_date=today.replace(day=1),
            due_day=today.day,
        )
    )
    page.refresh()
    assert page.reminder.isVisible()
    assert page.reminder_text.text().startswith("1 payment to make.  Rent: due")
    page.reminder_button.click()
    assert page.views.currentWidget() is page.essentials
    assert page.month_picker.month() == today.replace(day=1)


# --- Essentials and commitments -------------------------------------------------------


def test_add_pay_and_unpay_an_essential(
    page: FinancePage, finance: FinanceServices, ledger: Ledger
) -> None:
    ledger.receive(300_000)
    page.show_view(ESSENTIALS)
    view = page.essentials
    dialog = view.new_essential()
    dialog.save.click()
    assert dialog.error.isVisible()
    dialog.name.setText("Rent")
    dialog.amount.setText("1,000")
    dialog.due_day.set_value(5)
    dialog.start.set_day(date(2026, 1, 1))
    dialog.save.click()
    assert view.cards["coverage"].value.text() == "3.00×"
    assert not page.toast.undo_button.isVisible()
    assert view.essentials.cell(0, "Status") == "Overdue"

    view.essentials.selectRow(0)
    payment = view.open_essential_payment()
    assert payment is not None and payment.amount.text() == "1000.00"
    payment.date.set_day(date(2026, 3, 5))
    payment.save.click()
    assert view.essentials.cell(0, "Status") == "Paid"
    assert page.toast.undo_button.isVisible()
    assert not view.pay_essential.isEnabled() and view.unpay_essential.isEnabled()
    view.unpay_essential.click()
    assert view.essentials.cell(0, "Status") == "Overdue"
    assert finance.transactions.search().outflow_minor == 100_000


def test_match_a_payment_already_recorded(
    page: FinancePage, finance: FinanceServices, ledger: Ledger
) -> None:
    ledger.spend(29_900, title="Recharge", on=date(2026, 3, 2))
    page.show_view(ESSENTIALS)
    view = page.essentials
    dialog = view.new_commitment()
    dialog.name.setText("Recharge")
    dialog.amount.setText("299")
    dialog.due_day.set_value(3)
    dialog.start.set_day(date(2026, 1, 1))
    dialog.save.click()
    view.commitments.selectRow(0)
    payment = view.open_commitment_payment()
    assert payment is not None
    payment.modes[type(payment.mode).LINK].setChecked(True)
    assert payment.payment.isVisible() and not payment.amount.isVisible()
    payment.save.click()
    assert view.commitments.cell(0, "Status") == "Paid"
    assert finance.transactions.search().total_count == 1


def test_skip_stop_and_delete_a_commitment(
    page: FinancePage, finance: FinanceServices, ledger: Ledger, monkeypatch: pytest.MonkeyPatch
) -> None:
    ledger.spend(500, title="Gym", on=date(2026, 2, 3), repeats_monthly=True)
    page.show_view(ESSENTIALS)
    view = page.essentials
    view.commitments.selectRow(0)
    view.skip_commitment.click()
    assert view.commitments.cell(0, "Status") == "Skipped"
    page.undo()
    assert view.commitments.cell(0, "Status") == "Overdue"
    view.stop_commitment.click()
    assert view.commitments.records == []
    view.show_stopped.setChecked(True)
    assert view.commitments.cell(0, "Name") == "Gym (stopped)"
    view.commitments.selectRow(0)
    questions = _agree(monkeypatch, planning_page, False, True)
    view.delete_commitment.click()
    assert len(view.commitments.records) == 1
    view.delete_commitment.click()
    assert view.commitments.records == [] and len(questions) == 2


@pytest.mark.parametrize("moving", [False, True])
def test_commitment_survives_an_unchanged_edit(
    page: FinancePage, finance: FinanceServices, ledger: Ledger, moving: bool
) -> None:
    if moving:
        entry = finance.cashflow.prepare_transfer(
            from_account_id=ledger.icici,
            from_envelope_id=ledger.savings,
            to_account_id=ledger.canara,
            amount_minor=5_000,
            moved_on=date(2026, 1, 5),
            notes="monthly",
        )
    else:
        entry = finance.expenses.prepare(
            account_id=ledger.icici,
            envelope_id=ledger.personal,
            amount_minor=5_000,
            spent_on=date(2026, 1, 5),
            category_id=ledger.category("Insurance"),
            necessity=Necessity.NON_ESSENTIAL,
            justification=Justification.JUSTIFIED,
            merchant="Insurer",
            payment_method=PaymentMethod.AUTO_DEBIT,
        )
    finance.recurring.create(
        CommitmentInput(
            entry=entry,
            frequency=Frequency.QUARTERLY,
            due_day=9,
            start_date=date(2026, 1, 5),
            end_date=date(2027, 1, 5),
        )
    )
    before = finance.recurring.month(MARCH.start).rows
    page.show_view(ESSENTIALS)
    page.essentials.commitments.selectRow(0)
    dialog = page.essentials.open_commitment()
    assert dialog is not None
    dialog.save.click()
    assert not dialog.isVisible(), dialog.error.text()
    assert finance.recurring.month(MARCH.start).rows == before


# --- Budget ---------------------------------------------------------------------------


def test_sliders_must_reach_100_percent(
    page: FinancePage, finance: FinanceServices, ledger: Ledger
) -> None:
    ledger.receive(1_000_000, on=date.today())
    page.month_picker.set_month(date.today())
    page.show_view(BUDGET)
    view = page.budget
    needs, _wants, savings = view.editor.rows
    assert not view.save_button.isEnabled()
    needs.slider.setValue(60)
    assert needs.box.value() == 60 and needs.amount.text() == "₹ 6,000.00"
    assert view.editor.total.text() == "Total 110%, 10% too much"
    assert not view.save_button.isEnabled()
    savings.box.setValue(9.5)
    assert view.editor.total.text() == "Total 99.5%, 0.5% left to share out"
    savings.slider.setValue(10)
    assert view.save_button.isEnabled()
    view.save_button.click()
    assert view.data is not None
    assert [line.percent_bp for line in view.data.lines] == [6_000, 3_000, 1_000]


def test_unsaved_sliders_survive_a_refresh(page: FinancePage) -> None:
    page.show_view(BUDGET)
    page.budget.editor.rows[0].slider.setValue(70)
    page.month_picker.back.click()
    assert page.budget.editor.rows[0].percent_bp == 7_000
    page.budget.reset_button.click()
    assert page.budget.editor.rows[0].percent_bp == 5_000


def test_new_profile_is_saved_then_used(
    page: FinancePage, finance: FinanceServices, monkeypatch: pytest.MonkeyPatch
) -> None:
    page.show_view(BUDGET)
    view = page.budget
    view.new_button.click()
    assert len(view.editor.rows) == 7 and view.editor.is_complete
    view.editor.rows[2].remove.click()
    view.editor.add_row()
    assert view.editor.is_complete
    view.save_button.click()
    assert [p.name for p in finance.budget.profiles()] == ["50/30/20", "My split"]
    assert view.use_button.isVisible()
    view.use_button.click()
    assert finance.budget.profiles()[1].is_active
    view.profile.set_value(finance.budget.profiles()[0].id)
    assert view.profile_name.text() == "50/30/20"
    view.use_button.click()
    view.profile.set_value(finance.budget.profiles()[1].id)
    _agree(monkeypatch, planning_page, True)
    view.delete_button.click()
    assert len(finance.budget.profiles()) == 1
    assert view.profile_name.text() == "50/30/20"


def test_switching_profile_asks_before_losing_changes(
    page: FinancePage, finance: FinanceServices, monkeypatch: pytest.MonkeyPatch
) -> None:
    other = finance.budget.create_profile(finance.budget.template("Other"))
    page.show_view(BUDGET)
    view = page.budget
    view.editor.rows[0].slider.setValue(70)
    _agree(monkeypatch, budget_page, False, True)
    view.profile.set_value(other)
    assert view.profile_name.text() == "50/30/20" and view.editor.rows[0].percent_bp == 7_000
    view.profile.set_value(other)
    assert view.profile_name.text() == "Other"


def test_keeping_a_profile_keeps_its_unsaved_changes(
    page: FinancePage, finance: FinanceServices, monkeypatch: pytest.MonkeyPatch
) -> None:
    other = finance.budget.create_profile(finance.budget.template("Other"))
    page.show_view(BUDGET)
    view = page.budget
    view.profile.set_value(other)
    view.profile_name.setText("Renamed")
    view.editor.rows[0].slider.setValue(35)
    _agree(monkeypatch, planning_page, False)
    view.delete_button.click()
    page.refresh()
    assert view.profile_name.text() == "Renamed" and view.editor.rows[0].percent_bp == 3_500


def test_a_slice_follows_an_envelope_or_categories(page: FinancePage, ledger: Ledger) -> None:
    page.show_view(BUDGET)
    row = page.budget.editor.rows[0]
    assert row.bucket is BudgetBucket.NEEDS
    names = {action.text(): action for action in row.menu.actions()}
    for name in ("Groceries", "Medical"):
        names[name].trigger()
    assert row.bucket is None
    assert set(row.category_ids) == {ledger.category("Groceries"), ledger.category("Medical")}
    assert row.tracks.text() == "2 categories"
    names["Money saved"].trigger()
    assert row.bucket is BudgetBucket.SAVINGS and row.category_ids == ()


def test_deficit_is_in_brackets_and_the_chart_dips(page: FinancePage, ledger: Ledger) -> None:
    ledger.receive(100_000)
    ledger.spend(150_000, envelope_id=ledger.family)
    page.show_view(BUDGET)
    view = page.budget
    texts = _texts(view)
    assert {"(500.00)", "(50.0)", "YEAR TOTAL", "Target"} <= texts
    assert not view.chart.is_empty
    assert "Savings: -50.0%" in view.chart.view.describe(2)
    page.month_picker.set_month(date(2025, 3, 1))
    assert view.chart.is_empty


def test_late_income_notice(page: FinancePage, ledger: Ledger) -> None:
    ledger.receive(100_000)
    page.show_view(BUDGET)
    view = page.budget
    assert not view.income_notice.isVisible()
    ledger.receive(100_000)
    page.refresh()
    assert view.income_notice.isVisible()
    view.use_income.click()
    assert not view.income_notice.isVisible()
    assert view.data is not None and view.data.income_minor == 200_000


# --- Waste ----------------------------------------------------------------------------


def test_review_suspected_waste(page: FinancePage, ledger: Ledger) -> None:
    ledger.receive(1_000_000)
    ledger.spend(50_000, title="Shoes", tags=("impulse",))
    ledger.spend(20_000, title="Late fee")
    page.show_view(WASTE)
    view = page.waste
    assert view.cards["suspected"].value.text() == "₹ 700.00"
    assert view.table.cell(0, "Status") == "Suspected: Impulse"
    view.table.selectRow(0)
    view.unwanted_button.click()
    assert view.cards["confirmed"].value.text() == "₹ 500.00"
    assert view.cards["of_income"].value.text() == "5.0%"
    view.table.selectRow(1)
    view.justified_button.click()
    assert view.cards["suspected"].value.text() == "₹ 0.00"
    page.undo()
    assert view.cards["suspected"].value.text() == "₹ 200.00"


def test_tags_are_typed_in_the_expense_dialog(page: FinancePage, finance: FinanceServices) -> None:
    dialog = page.add_expense()
    dialog.amount.setText("5")
    dialog.title.setText("Toy")
    dialog.tags.setText("Impulse, gift,, impulse ")  # type: ignore[attr-defined]
    dialog.save.click()
    (row,) = finance.transactions.search().rows
    assert row.tags == ("gift", "impulse")
    again = page.edit_transaction(row.id)
    assert again is not None
    again.tags.setText("")  # type: ignore[attr-defined]
    again.save.click()
    assert finance.transactions.get(row.id).tags == ()


# --- Goals ----------------------------------------------------------------------------


def test_goal_from_start_to_finish(
    page: FinancePage, finance: FinanceServices, monkeypatch: pytest.MonkeyPatch
) -> None:
    page.show_view(GOALS)
    view = page.goals
    dialog = view.new_goal()
    dialog.name.setText("Mixer")
    dialog.target.setText("5000")
    dialog.monthly.setText("1000")
    dialog.save.click()
    (card,) = view.goal_cards
    assert card.percent.text() == "0.0%"
    card.add_button.click()
    payment = QApplication.activeModalWidget()
    payment.save.click()  # type: ignore[union-attr]
    (card,) = view.goal_cards
    assert (card.percent.text(), card.bar.value()) == ("20.0%", 20)
    assert finance.transactions.search().total_count == 0  # Saving is not an expense.
    card.history_button.click()
    card.table.selectRow(0)
    questions = _agree(monkeypatch, planning_page, False, True, True)
    card.remove_button.click()
    assert "cannot be undone" in questions[0]
    assert view.goal_cards[0].percent.text() == "20.0%"
    card.remove_button.click()
    assert view.goal_cards[0].percent.text() == "0.0%"
    view.delete_goal(view.goal_cards[0].goal)
    assert view.goal_cards == []


def test_an_installment_is_recorded_as_an_expense(
    page: FinancePage, finance: FinanceServices
) -> None:
    finance.savings.create(
        GoalInput(
            name="Course",
            goal_type=FinancialGoalType.INSTALLMENT,
            target_amount_minor=300_000,
            monthly_contribution_minor=100_000,
            start_date=date(2026, 1, 1),
        )
    )
    page.show_view(GOALS)
    dialog = page.goals.open_contribution(page.goals.goal_cards[0].goal)
    dialog.save.click()
    assert page.goals.goal_cards[0].figures["Paid"] == "₹ 1,000.00 of ₹ 3,000.00"
    assert finance.transactions.search().outflow_minor == 100_000
    page.undo()
    assert page.goals.goal_cards[0].goal.saved_minor == 0


def test_table_states_have_words(page: FinancePage) -> None:
    from app import labels

    assert set(labels.DUE_STATE) == set(DueState)
