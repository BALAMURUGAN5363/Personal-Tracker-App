"""Allocation profiles, this month's budget and the 50/30/20 analysis."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
)

from app import labels
from app.core.constants import CURRENCY_SYMBOL, NOT_AVAILABLE, BudgetBucket
from app.core.exceptions import PersonalPulseError
from app.core.money_utils import format_inr, format_percent
from app.schemas.common import validated
from app.schemas.planning import (
    AnalysisRow,
    BudgetAnalysis,
    BudgetLine,
    MonthBudget,
    ProfileInput,
    ProfileRead,
    SliceInput,
    SliceRead,
)
from app.services.finance import FinanceServices
from app.ui.components.allocation_editor import AllocationEditor
from app.ui.components.chart_widget import AllocationChart
from app.ui.components.confirmation_dialog import confirm
from app.ui.components.inputs import ChoiceBox
from app.ui.components.summary_card import set_negative, set_tone
from app.ui.pages.finance_dashboard import clear_grid
from app.ui.pages.planning_page import PlanningPage, button
from app.ui.styles.tokens import Tokens

_RIGHT = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
_ANALYSIS_HEADINGS = (
    "Month",
    "Income (₹)",
    "Needs (₹)",
    "Needs %",
    "Wants (₹)",
    "Wants %",
    "Savings (₹)",
    "Savings %",
)


class BudgetPage(PlanningPage[FinanceServices]):
    def __init__(self, services: FinanceServices, tokens: Tokens) -> None:
        super().__init__(services, tokens)
        self._month = date.today().replace(day=1)
        self._profiles: list[ProfileRead] = []
        self._loaded: int | None = None  # The profile in the editor; None for a new one.
        self._is_dirty = False
        self.data: MonthBudget | None = None
        self.analysis: BudgetAnalysis | None = None

        # The month.
        layout = self._add_section("Budget for the month")
        self.month_note = self._hint()
        layout.addWidget(self.month_note)
        self.lines = QGridLayout()
        self.lines.setHorizontalSpacing(12)
        self.lines.setVerticalSpacing(10)
        self.lines.setColumnStretch(5, 1)
        layout.addLayout(self.lines)
        self.untracked = self._hint()
        layout.addWidget(self.untracked)
        self.income_notice = QFrame()
        self.income_notice.setObjectName("notice")
        notice = QHBoxLayout(self.income_notice)
        notice.setContentsMargins(12, 8, 12, 8)
        self.income_text = QLabel()
        self.income_text.setWordWrap(True)
        self.use_income = button("Use recorded income", self._use_recorded_income)
        notice.addWidget(self.income_text, stretch=1)
        notice.addWidget(self.use_income)
        layout.addWidget(self.income_notice)

        # The profile.
        self.new_button = button("New profile", self.new_profile)
        self.delete_button = button("Delete", self._delete_profile)
        layout = self._add_section("How income is divided", self.new_button, self.delete_button)
        chooser = QHBoxLayout()
        self.profile = ChoiceBox()
        self.profile.setAccessibleName("Profile")
        self.profile_name = QLineEdit()
        self.profile_name.setMaxLength(80)
        self.profile_name.setPlaceholderText("Profile name")
        self.profile_name.setAccessibleName("Profile name")
        self.use_button = button("Use this profile", self._activate)
        chooser.addWidget(self.profile, stretch=1)
        chooser.addWidget(self.profile_name, stretch=1)
        chooser.addWidget(self.use_button)
        layout.addLayout(chooser)
        self.profile_note = self._hint()
        layout.addWidget(self.profile_note)
        self.editor = AllocationEditor()
        layout.addWidget(self.editor)
        footer = QHBoxLayout()
        self.reset_button = button("Reset", self._reset)
        self.save_button = button("Save profile", self.save_profile, primary=True)
        footer.addStretch(1)
        footer.addWidget(self.reset_button)
        footer.addWidget(self.save_button)
        layout.addLayout(footer)
        self.profile.currentIndexChanged.connect(self._on_profile_chosen)
        self.profile_name.textEdited.connect(self._on_edit)
        self.editor.changed.connect(self._on_edit)

        # The year.
        layout = self._add_section("50/30/20 analysis")
        self.analysis_note = self._hint()
        layout.addWidget(self.analysis_note)
        self.table = QGridLayout()
        self.table.setHorizontalSpacing(8)
        self.table.setVerticalSpacing(6)
        self.table.setColumnStretch(0, 1)
        layout.addLayout(self.table)
        self.chart = AllocationChart(tokens)
        self.content.addWidget(self.chart)
        self.content.addStretch(1)

    # --- Showing ----------------------------------------------------------------------

    def set_theme(self, tokens: Tokens) -> None:
        super().set_theme(tokens)
        self.chart.set_theme(tokens)

    def refresh(self, month: date) -> None:
        self._month = month
        self.data = self._services.budget.month(month)
        self.analysis = self._services.budget.analysis(month.year)
        self._show_month(self.data)
        self._show_profiles()
        self.editor.set_income(self.data.recorded_income_minor)
        self._show_analysis(self.analysis)

    def _show_month(self, data: MonthBudget) -> None:
        text = f"{labels.format_month(data.month)} · income {format_inr(data.income_minor)}"
        if data.profile_name:
            text += f" · {data.profile_name}"
        if data.is_closed:
            text += " · closed, so changing a profile does not affect it"
        elif not data.income_minor:
            text += " · amounts appear once income is recorded"
        self.month_note.setText(text)

        clear_grid(self.lines)
        for column, heading in enumerate(
            ("", "Share", "Budget", "Actual", "Left", "Used", "Status")
        ):
            self._cell(self.lines, 0, column, heading, right=0 < column < 5, name="hint")
        for row, line in enumerate(data.lines, start=1):
            self._add_line(row, line)

        self.untracked.setVisible(bool(data.untracked_minor))
        self.untracked.setText(
            f"{format_inr(data.untracked_minor)} was spent outside these shares."
        )
        stale = data.is_closed and data.income_minor != data.recorded_income_minor
        self.income_notice.setVisible(stale)
        self.income_text.setText(
            f"This month was closed with {format_inr(data.income_minor)} of income, but "
            f"{format_inr(data.recorded_income_minor)} is recorded now. "
            "The percentages stay the same either way."
        )

    def _add_line(self, row: int, line: BudgetLine) -> None:
        saving = line.bucket is BudgetBucket.SAVINGS
        self._cell(self.lines, row, 0, line.name)
        self._cell(self.lines, row, 1, labels.format_bp(line.percent_bp), right=True)
        self._cell(self.lines, row, 2, format_inr(line.allocated_minor), right=True)
        for column, amount in ((3, line.actual_minor), (4, line.remaining_minor)):
            if column == 4 and saving:
                continue  # Saving more than planned leaves nothing to spend.
            cell = self._cell(self.lines, row, column, _bracketed(amount), right=True)
            set_negative(cell, amount is not None and amount < 0)
        tone = labels.BUDGET_TONE.get(line.status) if line.status else None
        status = labels.BUDGET_STATUS[line.status] if line.status else ""
        if line.actual_minor is None:
            status = "Not tracked"
        elif saving and line.remaining_minor is not None and line.allocated_minor:
            met = line.remaining_minor <= 0
            tone = "good" if met else "info"
            status = "Target met" if met else f"{format_inr(line.remaining_minor)} short"
        used = QProgressBar()
        used.setRange(0, 100)
        used.setTextVisible(False)
        used.setMinimumWidth(40)
        percent = line.used_percent
        used.setValue(0 if percent is None else int(min(max(percent, 0), 100)))
        used.setToolTip(format_percent(percent))
        used.setAccessibleName(f"{line.name}: {format_percent(percent)} used")
        set_tone(used, tone)
        self.lines.addWidget(used, row, 5)
        if not saving and status and percent is not None:
            status += f" · {format_percent(percent)}"
        set_tone(self._cell(self.lines, row, 6, status), tone)

    def _show_analysis(self, data: BudgetAnalysis) -> None:
        outside = data.total.outside_minor
        text = (
            f"{data.year}. Needs is what left the Family envelope, Wants the Personal envelope, "
            "and Savings is income less both. A card bill counts when it is paid from one of "
            "them, so card purchases are not counted again."
        )
        if outside:
            text += f" {format_inr(outside)} was paid from elsewhere and is in neither."
        self.analysis_note.setText(text)
        clear_grid(self.table)
        for column, heading in enumerate(_ANALYSIS_HEADINGS):
            self._cell(self.table, 0, column, heading, right=column > 0, name="hint")
        for number, row in enumerate(data.months, start=1):
            self._add_analysis_row(number, f"{row.month:%b}", row)
        self._add_analysis_row(13, "YEAR TOTAL", data.total, name="strong")
        self._cell(self.table, 14, 0, "Target", name="hint")
        for column, bucket in ((3, BudgetBucket.NEEDS), (5, BudgetBucket.WANTS), (7, _SAVED)):
            text = labels.format_bp(data.target_bp[bucket]).removesuffix("%")
            self._cell(self.table, 14, column, text, right=True, name="hint")
        self.chart.set_rows(data.months)

    def _add_analysis_row(
        self, number: int, title: str, row: AnalysisRow, *, name: str = ""
    ) -> None:
        deficit = row.savings_minor < 0
        texts = (
            title,
            _plain(row.income_minor),
            _plain(row.needs_minor),
            _plain_percent(row.needs_percent),
            _plain(row.wants_minor),
            _plain_percent(row.wants_percent),
            _plain(row.savings_minor),
            _plain_percent(row.savings_percent),
        )
        for column, text in enumerate(texts):
            cell = self._cell(self.table, number, column, text, right=column > 0, name=name)
            if column >= 6:
                set_negative(cell, deficit)

    @staticmethod
    def _cell(
        grid: QGridLayout, row: int, column: int, text: str, *, right: bool = False, name: str = ""
    ) -> QLabel:
        label = QLabel(text)
        label.setObjectName(name)
        if right:
            label.setAlignment(_RIGHT)
        grid.addWidget(label, row, column)
        return label

    # --- Profiles ---------------------------------------------------------------------

    def _show_profiles(self) -> None:
        self._profiles = self._services.budget.profiles()
        if self._is_dirty:
            return  # A refresh must not throw away sliders the user is moving.
        known = {profile.id for profile in self._profiles}
        if self._loaded not in known:
            active = next((p for p in self._profiles if p.is_active), None)
            self._loaded = active.id if active else None
        self._fill_chooser()
        self._load_editor()

    def _fill_chooser(self) -> None:
        options: list[tuple[str, int | None]] = [
            (f"{p.name} (in use)" if p.is_active else p.name, p.id) for p in self._profiles
        ]
        if self._loaded is None:
            options.append(("New profile", None))
        self.profile.blockSignals(True)
        self.profile.set_options(options)
        self.profile.set_value(self._loaded)
        self.profile.blockSignals(False)

    @property
    def _current(self) -> ProfileRead | None:
        return next((p for p in self._profiles if p.id == self._loaded), None)

    def _load_editor(self) -> None:
        profile = self._current
        if profile is not None:
            self._fill_editor(profile.name, profile.slices)
        self._is_dirty = False
        self._show_profile_state()

    def _fill_editor(self, name: str, parts: tuple[SliceInput | SliceRead, ...]) -> None:
        self.profile_name.setText(name)
        self.editor.load(parts, self._services.expenses.categories())

    def _on_profile_chosen(self) -> None:
        chosen = self.profile.value()
        if chosen == self._loaded:
            return
        if self._is_dirty and not confirm(self, "Discard your changes to this profile?", "Discard"):
            self._fill_chooser()
            return
        self._loaded = chosen
        self._is_dirty = False
        self._fill_chooser()
        self._load_editor()

    def new_profile(self) -> None:
        """Start from a seven-way split, which is saved only when the user says so."""
        if self._is_dirty and not confirm(self, "Discard your changes to this profile?", "Discard"):
            return
        names = {profile.name.casefold() for profile in self._profiles}
        number = 1
        while (name := "My split" if number == 1 else f"My split {number}").casefold() in names:
            number += 1
        start = self._services.budget.template(name)
        self._loaded = None
        self._fill_chooser()
        self._fill_editor(start.name, start.slices)
        self._is_dirty = True
        self._show_profile_state()

    def _on_edit(self) -> None:
        self._is_dirty = True
        self._show_profile_state()

    def _show_profile_state(self) -> None:
        profile = self._current
        self.save_button.setEnabled(self._is_dirty and self.editor.is_complete)
        self.reset_button.setEnabled(self._is_dirty)
        self.use_button.setVisible(profile is not None and not profile.is_active)
        self.use_button.setEnabled(not self._is_dirty)
        self.delete_button.setEnabled(
            profile is not None and not profile.is_active and not profile.is_system
        )
        self.profile_note.setText(
            "Not saved yet. Saving keeps it for later; it is not used until you choose it."
            if profile is None
            else "Changes apply from this month on. Past months keep the split they had."
        )

    def _reset(self) -> None:
        self._is_dirty = False
        self._show_profiles()

    def save_profile(self) -> None:
        service = self._services.budget
        try:
            data = validated(
                ProfileInput, name=self.profile_name.text(), slices=self.editor.slices()
            )
            if self._loaded is None:
                self._loaded = service.create_profile(data)
            else:
                service.update_profile(self._loaded, data)
        except PersonalPulseError as exc:
            self.failed.emit(str(exc))
            return
        self._is_dirty = False
        self.changed.emit(f"Saved the profile “{data.name}”", False)

    def _activate(self) -> None:
        if profile := self._current:
            self._run(
                lambda: self._services.budget.activate(profile.id),
                f"Now using “{profile.name}”, from this month on",
            )

    def _delete_profile(self) -> None:
        if profile := self._current:
            was_dirty, self._is_dirty = self._is_dirty, False
            if not self._delete(self._services.budget.delete_profile, profile.id, profile.name):
                self._is_dirty = was_dirty

    def _use_recorded_income(self) -> None:
        self._run(
            lambda: self._services.budget.use_recorded_income(self._month),
            f"Updated the income for {labels.format_month(self._month)}",
        )


_SAVED = BudgetBucket.SAVINGS


def _bracketed(amount_minor: int | None) -> str:
    return format_inr(amount_minor, parentheses=True)


def _plain(amount_minor: int) -> str:
    """Without the symbol, which the column heading already has."""
    return _bracketed(amount_minor).replace(f"{CURRENCY_SYMBOL} ", "")


def _plain_percent(value: Decimal | None) -> str:
    if value is None:
        return NOT_AVAILABLE
    return f"({abs(value)})" if value < 0 else str(value)
