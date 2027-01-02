from __future__ import annotations

from collections.abc import Iterator
from datetime import date

import pytest
from PySide6.QtWidgets import QApplication, QLabel

from app.schemas.health import HabitInput, HealthEntryInput
from app.schemas.planning import EssentialInput
from app.services.finance import FinanceServices
from app.services.health import HealthServices
from app.services.system import SystemServices
from app.ui.components.spending_heatmap import describe, strength
from app.ui.main_window import MainWindow
from app.ui.navigation import Section
from app.ui.pages.monthly_comparison_page import AVERAGE, LAST_YEAR, MONTH, PREVIOUS, QUARTER
from app.ui.theme_manager import ThemeManager
from tests.ledger import APRIL, MARCH, Ledger
from tests.ui.windows import destroy

COMPARE = 6


@pytest.fixture
def window(
    qt_app: QApplication, finance: FinanceServices, health: HealthServices, system: SystemServices
) -> Iterator[MainWindow]:
    window = MainWindow(ThemeManager(qt_app), finance, health, system)
    window.show()
    yield window
    destroy(window)


def _texts(window: MainWindow) -> str:
    QApplication.processEvents()
    labels = window.pages.currentWidget().findChildren(QLabel)
    return "\n".join(label.text() for label in labels if label.isVisible())


# --- Overview -------------------------------------------------------------------------


def test_overview_opens_empty_in_both_themes(window: MainWindow) -> None:
    for _ in range(2):
        cards = {key: card.value.text() for key, card in window.overview_page.cards.items()}
        assert cards == {
            "income": "₹ 0.00",
            "expenditure": "₹ 0.00",
            "savings": "₹ 0.00",
            "unwanted": "₹ 0.00",
            "total": "₹ 0.00",
            "payments": "0",
            "entry": "Not logged",
            "habits": "N/A",
            "missing": "None",
        }
        window.sidebar.theme_button.click()
    assert "does not show that one causes the other" in _texts(window)


def test_overview_follows_what_is_recorded(
    window: MainWindow, finance: FinanceServices, health: HealthServices, ledger: Ledger
) -> None:
    today = date.today()
    ledger.receive(100_000, on=today)
    ledger.spend(125_050, on=today)
    health.entries.create(HealthEntryInput(entry_date=today, values={"steps": 9_000, "mood": 4}))
    health.habits.create(HabitInput(name="Walk", start_date=today))
    finance.essentials.create(
        EssentialInput(
            name="Rent",
            expected_amount_minor=5_000,
            start_date=today.replace(day=1),
            due_day=today.day,
        )
    )
    window.navigate_to(Section.FINANCE)
    window.navigate_to(Section.OVERVIEW)
    page = window.overview_page
    cards = {key: card.value.text() for key, card in page.cards.items()}
    assert cards["savings"] == "-₹ 250.50"
    assert cards["entry"] == "Logged"
    assert page.cards["entry"].caption.text() == "2 values filled in"
    assert (cards["habits"], cards["payments"]) == ("0.0%", "1")
    assert "Estimate" in page.cards["expenditure"].caption.text()
    dashboard = finance.cashflow.summary(window.finance_page.date_filter.period())
    assert page.data is not None and page.data.summary == dashboard
    assert "Spending is above income" in _texts(window)

    page.view_button.click()
    assert window.current_section is Section.FINANCE
    assert window.finance_page.views.currentWidget() is window.finance_page.essentials


def test_overview_buttons_open_the_forms(window: MainWindow) -> None:
    window.overview_page.log_button.click()
    assert window.current_section is Section.HEALTH
    window.navigate_to(Section.OVERVIEW)
    window.overview_page.expense_button.click()
    assert window.current_section is Section.FINANCE


# --- Comparison -----------------------------------------------------------------------


def test_comparison_opens_empty_for_every_choice(window: MainWindow) -> None:
    window.navigate_to(Section.FINANCE)
    window.finance_page.show_view(COMPARE)
    page = window.finance_page.comparison
    assert not window.finance_page.date_filter.isVisible()
    assert not window.finance_page.month_picker.isVisible()
    for choice in (AVERAGE, LAST_YEAR, MONTH, QUARTER, PREVIOUS):
        page.against.set_value(choice)
        window.sidebar.theme_button.click()
        assert page.figures.cell(1, "% change") == "N/A"
        # An average of no months is not an amount of zero.
        nothing = "N/A" if choice == AVERAGE else "₹ 0.00"
        assert page.figures.item(1, 2).text() == page.figures.cell(1, "Change") == nothing
        assert page.quarter.isVisible() is page.other_quarter.isVisible() is (choice == QUARTER)
        assert page.other_month.isVisible() is (choice == MONTH)
    assert page.heatmap.is_empty and page.weekdays.is_empty and page.year_chart.is_empty


def test_comparison_shows_two_months(window: MainWindow, ledger: Ledger) -> None:
    ledger.receive(100_000)
    ledger.spend(40_000, on=date(2026, 3, 2), category_id=ledger.category("Groceries"))
    ledger.receive(100_000, on=APRIL.start)
    ledger.spend(50_000, on=date(2026, 4, 6), category_id=ledger.category("Groceries"))
    window.navigate_to(Section.FINANCE)
    window.finance_page.show_view(COMPARE)
    page = window.finance_page.comparison
    page.month.set_month(APRIL.start)
    headings = [page.figures.horizontalHeaderItem(i).text() for i in range(5)]
    assert headings == ["Figure", "Apr 2026", "Mar 2026", "Change", "% change"]
    row = [page.figures.item(1, column).text() for column in range(5)]
    assert row == ["Expenditure", "₹ 500.00", "₹ 400.00", "+₹ 100.00", "+25.0%"]
    assert page.categories.cell(0, "Category") == "Groceries"
    assert not page.heatmap.is_empty
    page.heatmap.grab()
    monday = page.weekdays.bars[0]
    assert (monday.value, monday.hint) == ("₹ 125.00", "4 days")

    page.year_picker.set_month(MARCH.start)
    assert page.months.cell(2, "Savings") == "₹ 600.00"
    assert [page.months.cell(12, h) for h in ("Month", "Expenses", "Savings", "Income")] == [
        "Year total",
        "₹ 900.00",
        "₹ 1,100.00",
        "₹ 2,000.00",
    ]


def test_quarter_and_year_pickers(window: MainWindow) -> None:
    page = window.finance_page.comparison
    page.quarter.set_month(date(2026, 2, 14))
    assert page.quarter.label.text() == "Jan – Mar 2026"
    page.quarter.back.click()
    assert page.quarter.month() == date(2025, 10, 1)
    page.year_picker.set_month(date(2026, 7, 1))
    page.year_picker.back.click()
    assert page.year_picker.label.text() == "2025"


def test_heatmap_strength_and_cells(window: MainWindow, ledger: Ledger) -> None:
    assert strength(0, 100) == 0
    assert 0.14 < strength(1, 100) < strength(50, 100) < strength(100, 100) == 1
    ledger.spend(40_000, on=date(2026, 3, 2))
    page = window.finance_page.comparison
    page.month.set_month(MARCH.start)
    calendar = page.heatmap.calendar
    found = calendar.day_at(calendar.cell(1).center())
    assert found is not None
    assert describe(found) == "Monday, 02 Mar 2026\nSpent: ₹ 400.00"
    # March 2026 begins on a Sunday, so the cells before it are empty.
    assert calendar.day_at(calendar.cell(-1).center()) is None
