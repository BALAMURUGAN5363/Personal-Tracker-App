from __future__ import annotations

from collections.abc import Iterator
from datetime import date, time, timedelta

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from app.core.constants import GoalPeriod, HealthGoalType, MetricDataType
from app.core.date_utils import DatePreset
from app.schemas.health import HabitInput, HealthEntryInput, MetricInput
from app.services.finance import FinanceServices
from app.services.health import HealthServices
from app.services.system import SystemServices
from app.ui.dialogs.add_health_entry import AddHealthEntryDialog
from app.ui.main_window import MainWindow
from app.ui.navigation import Section
from app.ui.pages import planning_page
from app.ui.pages.health_page import HealthPage
from app.ui.theme_manager import ThemeManager
from tests.ledger import MARCH
from tests.ui.windows import destroy
from tests.wellness import log, metric_id

DASHBOARD, LOG, ANALYTICS, HABITS = range(4)


@pytest.fixture
def page(
    qt_app: QApplication, finance: FinanceServices, health: HealthServices, system: SystemServices
) -> Iterator[HealthPage]:
    """The Health section, showing March 2026."""
    window = MainWindow(ThemeManager(qt_app), finance, health, system)
    window.show()
    window.navigate_to(Section.HEALTH)
    window.health_page.date_filter.set_custom(MARCH)
    yield window.health_page
    destroy(window)


def _window(page: HealthPage) -> MainWindow:
    window = page.window()
    assert isinstance(window, MainWindow)
    return window


def test_every_view_opens_empty_in_both_themes(page: HealthPage) -> None:
    for view in range(4):
        page.show_view(view)
        _window(page).sidebar.theme_button.click()
        QApplication.processEvents()
        assert page.date_filter.isVisible() is (view != HABITS)
    cards = page.dashboard.cards
    assert cards["weight"].value.text() == "N/A"
    assert cards["weight"].caption.text() == "7 days N/A · 30 days N/A"
    assert cards["total_steps"].value.text() == "0"
    assert all(chart.is_empty for chart in page.dashboard.charts.values())


def test_dashboard_shows_the_figures(page: HealthPage, health: HealthServices) -> None:
    log(health, 1, weight_kg=72.2, steps=6400, workout_type="Yoga", mood=3)
    log(health, 2, weight_kg=72, steps=9000, asleep=time(23), awake=time(6, 15))
    log(health, 4, water_l=0)
    page.refresh()
    dashboard = page.dashboard
    shown = {key: card.value.text() for key, card in dashboard.cards.items()}
    assert shown == {
        "weight": "72.1",
        "sleep": "7.25",
        "total_steps": "15,400",
        "daily_steps": "7,700",
        "active_days": "1",
        "water": "0",
        "workout": "0",
        "calories": "N/A",
        "mood": "3",
    }
    assert dashboard.note.text().startswith("3 days logged, 28 missing.")
    assert not dashboard.charts["water_l"].is_empty
    assert dashboard.charts["workout_min"].is_empty
    assert [bar.name for bar in dashboard.workouts.bars] == ["Yoga"]
    text = dashboard.charts["steps"]._describe(2)
    assert text.splitlines()[:2] == ["03 Mar 2026", "Not logged"]


def test_long_periods_draw_only_the_average(page: HealthPage, health: HealthServices) -> None:
    log(health, 1, steps=6400)
    page.date_filter.preset.set_value(DatePreset.THIS_YEAR)
    chart = page.dashboard.charts["steps"]
    metric = health.metrics.metric(metric_id(health, "steps"))
    year = type(MARCH)(date(2026, 1, 1), date(2026, 12, 31))
    chart.set_trend(metric, health.analytics.trend("steps", year, today=year.end))
    assert not chart.shows_days and not chart.is_empty


def test_hidden_metrics_leave_the_screens(page: HealthPage, health: HealthServices) -> None:
    health.metrics.set_active(metric_id(health, "mood"), False)
    health.metrics.create(MetricInput(display_name="Meditated", data_type=MetricDataType.BOOLEAN))
    page.refresh()
    assert page.dashboard.cards["mood"].isHidden()
    assert page.dashboard.charts["mood"].isHidden()
    page.show_view(LOG)
    table = page.entries.table
    headers = [table.horizontalHeaderItem(i).text() for i in range(table.columnCount())]
    assert "Mood (1-5)" not in headers and "Meditated" in headers
    dialog = page.add_entry()
    assert "mood" not in dialog.fields and "meditated" in dialog.fields
    dialog.reject()


def test_ctrl_h_logs_today_from_any_section(page: HealthPage, health: HealthServices) -> None:
    window = _window(page)
    window.navigate_to(Section.OVERVIEW)
    window.activateWindow()
    assert QTest.qWaitForWindowActive(window)
    QTest.keyClick(window, Qt.Key.Key_H, Qt.KeyboardModifier.ControlModifier)
    assert window.current_section is Section.HEALTH
    dialog = page.findChild(AddHealthEntryDialog)
    assert dialog is not None
    dialog.save.click()
    assert dialog.error.text() == "Fill in at least one thing for this day"
    dialog.sleep_start.setText("10:30 pm")
    dialog.wake_time.setText("06:15")
    assert dialog.sleep_hint.text() == "7.75 hrs from these times"
    dialog.fields["steps"].set_value(8123)
    dialog.fields["mood"].set_value(4)
    dialog.save.click()
    entry = health.entries.on(date.today())
    assert entry is not None
    assert entry.values == {"sleep_hrs": 7.75, "steps": 8123, "mood": 4}
    assert page.toast.message.text().startswith("Logged")

    again = page.add_entry()
    assert again.fields["steps"].state() == "8123"
    assert again.fields["sleep_hrs"].state() == ""
    again.fields["sleep_hrs"].set_value(7)
    assert again.sleep_hint.text() == "The hours you typed are used"
    again.save.click()
    updated = health.entries.on(date.today())
    assert updated is not None and updated.sleep_is_manual
    assert updated.values["sleep_hrs"] == 7


def test_bad_input_keeps_the_dialog_open(page: HealthPage, health: HealthServices) -> None:
    dialog = page.add_entry()
    for widget, text, message in (
        (dialog.fields["steps"].edit, "lots", "Steps: “lots” is not a number"),
        (dialog.sleep_start, "25:00", "“25:00” is not a time"),
    ):
        widget.setText(text)
        dialog.save.click()
        assert dialog.error.text().startswith(message)
        widget.setText("")
    assert dialog.isVisible()
    assert health.entries.on(date.today()) is None
    dialog.reject()


def test_changing_the_date_never_mixes_two_days(page: HealthPage, health: HealthServices) -> None:
    today = date.today()
    first, second = today - timedelta(days=2), today - timedelta(days=1)
    for day, steps in ((first, 111), (second, 222)):
        health.entries.create(HealthEntryInput(entry_date=day, values={"steps": steps}))
    dialog = page.add_entry()
    dialog.date.set_day(first)
    assert dialog.fields["steps"].state() == "111"
    dialog.date.set_day(second)
    assert dialog.fields["steps"].state() == "222"
    dialog.fields["steps"].set_value(333)
    dialog.date.set_day(first)
    assert dialog.date.day() == second
    assert "unsaved changes" in dialog.error.text()
    dialog.save.click()
    saved = [health.entries.on(day) for day in (first, second)]
    assert [entry and entry.values["steps"] for entry in saved] == [111, 333]

    blank = page.add_entry()
    blank.fields["steps"].set_value(5)
    blank.date.set_day(today - timedelta(days=3))
    assert blank.fields["steps"].state() == "5"  # A free day takes what was typed.
    blank.date.set_day(first)
    assert blank.date.day() == today - timedelta(days=3)
    blank.reject()


def test_edit_fill_and_delete_from_the_log(
    page: HealthPage, health: HealthServices, monkeypatch: pytest.MonkeyPatch
) -> None:
    log(health, 1, steps=1)
    log(health, 31, steps=3, sleep_hrs=7)
    page.show_view(LOG)
    view = page.entries
    assert view.note.text().startswith("2 days logged. 29 days missing: 30 Mar 2026")
    assert view.table.cell(0, "Sleep (hrs)") == "7 (typed)"
    assert not view.edit_button.isEnabled()
    fill = view.fill_missing()
    assert fill is not None and fill.date.day() == date(2026, 3, 30)
    fill.fields["steps"].set_value(2)
    fill.save.click()
    assert [view.table.cell(row, "Steps") for row in range(3)] == ["3", "2", "1"]

    view.table.selectRow(2)
    edit = view.edit_entry()
    assert edit is not None
    edit.date.set_day(date(2026, 3, 2))
    edit.save.click()
    assert view.table.cell(2, "Date") == "02 Mar 2026"
    view.table.selectRow(2)
    monkeypatch.setattr(planning_page, "confirm", lambda *_: False)
    view.delete_button.click()
    assert len(view.table.records) == 3
    monkeypatch.setattr(planning_page, "confirm", lambda *_: True)
    view.delete_button.click()
    assert len(view.table.records) == 2


def test_add_edit_hide_and_delete_a_metric(
    page: HealthPage, health: HealthServices, monkeypatch: pytest.MonkeyPatch
) -> None:
    page.show_view(ANALYTICS)
    view = page.analytics
    dialog = view.new_metric()
    dialog.name.setText("Snacks")
    dialog.kind.set_value(MetricDataType.CATEGORY)
    assert dialog.form.isRowVisible(dialog.choices)
    assert not dialog.form.isRowVisible(dialog.lowest)
    dialog.save.click()
    assert dialog.error.text() == "Enter at least one choice"
    dialog.choices.setText("None, Fruit, Sweets,")
    dialog.save.click()
    log(health, 1, snacks="Fruit")
    view.metric_choice.set_value(metric_id(health, "snacks"))
    page.refresh()
    assert [bar.name for bar in view.share.bars] == ["Fruit"]
    assert view.share.isVisible() and not view.trend.isVisible()
    assert view.cards["average"].value.text() == "N/A"

    row = len(view.metrics.records) - 1
    view.metrics.selectRow(row)
    edit = view.edit_metric()
    assert edit is not None and not edit.kind.isEnabled()
    edit.name.setText("Snack")
    edit.save.click()
    assert view.metrics.cell(row, "Metric") == "Snack"
    view.hide_button.click()
    assert view.metrics.cell(row, "Shown") == "Hidden"
    assert view.hide_button.text() == "Show"
    monkeypatch.setattr(planning_page, "confirm", lambda *_: True)
    view.delete_button.click()
    assert len(view.metrics.records) == row
    view.metrics.selectRow(0)
    assert not view.delete_button.isEnabled()


def test_every_metric_can_be_analysed(page: HealthPage, health: HealthServices) -> None:
    health.metrics.create(MetricInput(display_name="Yes", data_type=MetricDataType.BOOLEAN))
    health.metrics.create(MetricInput(display_name="Words", data_type=MetricDataType.TEXT))
    log(health, 1, steps=8000, yes=True, words="Hi", workout_type="Gym", mood=5)
    log(health, 2, month=2, steps=4000, yes=False)
    page.show_view(ANALYTICS)
    view = page.analytics
    for metric in health.metrics.metrics():
        view.metric_choice.set_value(metric.id)
        for against in range(3):
            view.against.setCurrentIndex(against)
            assert view.other.isVisible() is (against == 2)
    view.against.setCurrentIndex(0)
    view.metric_choice.set_value(metric_id(health, "steps"))
    assert view.comparison_note.text() == (
        "The average is up 4,000 steps (100.0%), which is better."
    )
    view.metric_choice.set_value(metric_id(health, "yes"))
    assert view.cards["average"].value.text() == "100%"
    assert "Exploratory only" in view.links_note.text()


def test_habits(page: HealthPage, health: HealthServices, monkeypatch: pytest.MonkeyPatch) -> None:
    page.show_view(HABITS)
    view = page.habits_goals
    dialog = view.new_habit()
    assert not dialog.form.isRowVisible(dialog.target)
    dialog.name.setText("Gym")
    dialog.period.set_value(GoalPeriod.WEEKLY)
    dialog.target.set_value(3)
    dialog.start.set_day(date.today() - timedelta(days=30))
    dialog.save.click()
    assert view.habits.cell(0, "How often") == "3 days a week"
    view.habits.selectRow(0)
    view.done_button.click()
    assert view.habits.cell(0, "Done") == "✓ Yes"
    assert view.habits.cell(0, "This period") == "1 of 3"
    assert view.done_button.text() == "Mark not done"
    view.day.set_day(date.today() - timedelta(days=1))
    assert view.habits.cell(0, "Done") == "No"
    edit = view.edit_habit()
    assert edit is not None and edit.target.value() == 3
    edit.target.set_value(1)
    edit.save.click()
    assert view.habits.cell(0, "Current streak") == "1 week"
    view.pause_habit_button.click()
    assert view.habits.cell(0, "Status") == "Paused"
    monkeypatch.setattr(planning_page, "confirm", lambda *_: True)
    view.delete_habit_button.click()
    assert view.habits.records == []


def test_habit_consistency_reaches_the_dashboard(page: HealthPage, health: HealthServices) -> None:
    habit = health.habits.create(HabitInput(name="Read", start_date=date(2026, 3, 30)))
    health.habits.set_done(habit, date(2026, 3, 31))
    page.refresh()
    bar = page.dashboard.habits.bars[0]
    assert (bar.name, bar.value, bar.hint) == ("Read", "50.0%", "1 of 2 days")


def test_goals(page: HealthPage, health: HealthServices, monkeypatch: pytest.MonkeyPatch) -> None:
    page.show_view(HABITS)
    view = page.habits_goals
    dialog = view.new_goal()
    assert dialog is not None
    dialog.metric_choice.setCurrentIndex(4)
    assert [dialog.kind.itemText(i) for i in range(dialog.kind.count())] == ["Done or logged"]
    dialog.metric_choice.setCurrentIndex(5)
    dialog.kind.set_value(HealthGoalType.MINIMUM)
    dialog.save.click()
    assert dialog.error.text() == "Enter the lowest value to aim for"
    dialog.period.set_value(GoalPeriod.WEEKLY)
    assert dialog.form.isRowVisible(dialog.measure)
    dialog.lowest.setText("150")
    dialog.save.click()
    assert view.goals.cell(0, "Goal") == "Workout (min): at least 150 min every week"
    health.entries.create(HealthEntryInput(entry_date=date.today(), values={"workout_min": 160}))
    page.refresh()
    assert view.goals.cell(0, "Now") == "160 min · Met"
    view.goals.selectRow(0)
    edit = view.edit_goal()
    assert edit is not None and not edit.metric_choice.isEnabled()
    edit.lowest.setText("200")
    edit.save.click()
    assert view.goals.cell(0, "Now") == "160 min · Not there yet"
    view.pause_goal_button.click()
    assert view.goals.cell(0, "Status") == "Paused"
    monkeypatch.setattr(planning_page, "confirm", lambda *_: True)
    view.delete_goal_button.click()
    assert view.goals.records == []


def test_ctrl_z_in_health_does_not_touch_finance(
    page: HealthPage, finance: FinanceServices
) -> None:
    window = _window(page)
    window.activateWindow()
    assert QTest.qWaitForWindowActive(window)
    QTest.keyClick(window, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
    assert window.current_section is Section.HEALTH
    assert page.toast.message.text() == "Undo works for finance entries only"
