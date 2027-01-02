"""Sliders that divide income into named shares."""

from __future__ import annotations

from collections.abc import Sequence

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QDoubleSpinBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from app.core.constants import FULL_ALLOCATION_BP, BudgetBucket
from app.core.money_utils import format_inr
from app.schemas.common import validated
from app.schemas.finance import CategoryRead
from app.schemas.planning import SliceInput, SliceRead
from app.services.finance.budget_service import BudgetService
from app.ui import labels
from app.ui.components.summary_card import set_tone

_HEADINGS = ("Name", "Share of income", "", "Amount", "Counts", "")


class _Row:
    """The controls for one share. The slider moves in whole percents, the box in tenths."""

    def __init__(self, part: SliceInput | SliceRead, categories: Sequence[CategoryRead]) -> None:
        self._categories = categories
        self.percent_bp = part.percent_bp
        self.name = QLineEdit(part.name)
        self.name.setMaxLength(80)
        self.name.setMinimumWidth(80)
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(0, 100)
        self.slider.setMinimumWidth(60)
        self.slider.setPageStep(5)
        self.box = QDoubleSpinBox()
        self.box.setDecimals(1)
        self.box.setRange(0, 100)
        self.box.setSuffix("%")
        self.box.setButtonSymbols(QDoubleSpinBox.ButtonSymbols.NoButtons)
        self.box.setFixedWidth(74)
        self.amount = QLabel()
        self.amount.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.amount.setMinimumWidth(96)
        self.tracks = QPushButton()
        self.tracks.setMinimumWidth(120)
        self.remove = QPushButton("Remove")
        self._menu = QMenu(self.tracks)
        self.tracks.setMenu(self._menu)
        self._buckets: dict[BudgetBucket, QAction] = {}
        self._category_actions: dict[int, QAction] = {}
        for bucket, text in labels.BUCKET.items():
            self._buckets[bucket] = self._option(text, part.bucket is bucket)
        self._menu.addSeparator()
        for category in categories:
            self._category_actions[category.id] = self._option(
                category.name, category.id in part.category_ids
            )
        for widget, purpose in (
            (self.name, "name"),
            (self.slider, "share"),
            (self.box, "percentage"),
            (self.remove, "remove"),
        ):
            widget.setAccessibleName(f"{part.name}: {purpose}")
        self.show_percent()
        self.show_tracks()

    def _option(self, text: str, checked: bool) -> QAction:
        action = self._menu.addAction(text.replace("&", "&&"))
        action.setCheckable(True)
        action.setChecked(checked)
        return action

    @property
    def widgets(self) -> tuple[QWidget, ...]:
        return (self.name, self.slider, self.box, self.amount, self.tracks, self.remove)

    @property
    def bucket(self) -> BudgetBucket | None:
        return next((b for b, action in self._buckets.items() if action.isChecked()), None)

    @property
    def category_ids(self) -> tuple[int, ...]:
        return tuple(i for i, action in self._category_actions.items() if action.isChecked())

    def on_track_chosen(self, chosen: QAction) -> None:
        """An envelope stands alone; categories can be combined."""
        if chosen.isChecked():
            for action in self._buckets.values():
                if action is not chosen:
                    action.setChecked(False)
            if chosen in self._buckets.values():
                for action in self._category_actions.values():
                    action.setChecked(False)
        self.show_tracks()

    def show_tracks(self) -> None:
        names = [c.name for c in self._categories if c.id in self.category_ids]
        if self.bucket is not None:
            text = labels.BUCKET[self.bucket]
        elif len(names) > 1:
            text = f"{len(names)} categories"
        else:
            text = names[0] if names else "Not tracked"
        self.tracks.setText(text.replace("&", "&&"))
        self.tracks.setToolTip(", ".join(names) or text)

    def show_percent(self) -> None:
        for widget, value in (
            (self.slider, self.percent_bp // 100),
            (self.box, self.percent_bp / 100),
        ):
            widget.blockSignals(True)
            widget.setValue(value)
            widget.blockSignals(False)

    @property
    def menu(self) -> QMenu:
        return self._menu


class AllocationEditor(QWidget):
    """Edits the shares of one profile. The total is shown as the sliders move."""

    changed = Signal()

    def __init__(self) -> None:
        super().__init__()
        self._income = 0
        self._categories: list[CategoryRead] = []
        self.rows: list[_Row] = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        self._grid = QGridLayout()
        self._grid.setHorizontalSpacing(8)
        self._grid.setVerticalSpacing(8)
        self._grid.setColumnStretch(0, 2)
        self._grid.setColumnStretch(1, 3)
        self._grid.setColumnStretch(4, 2)
        for column, text in enumerate(_HEADINGS):
            heading = QLabel(text)
            heading.setObjectName("hint")
            if text == "Amount":
                heading.setAlignment(Qt.AlignmentFlag.AlignRight)
            self._grid.addWidget(heading, 0, column)
        layout.addLayout(self._grid)
        footer = QHBoxLayout()
        self.add_button = QPushButton("Add share")
        self.add_button.clicked.connect(self.add_row)
        self.total = QLabel()
        self.total.setObjectName("strong")
        footer.addWidget(self.add_button)
        footer.addStretch(1)
        footer.addWidget(self.total)
        layout.addLayout(footer)

    @property
    def total_bp(self) -> int:
        return sum(row.percent_bp for row in self.rows)

    @property
    def is_complete(self) -> bool:
        return self.total_bp == FULL_ALLOCATION_BP

    def load(
        self,
        parts: Sequence[SliceInput | SliceRead],
        categories: list[CategoryRead],
    ) -> None:
        self._categories = categories
        for row in self.rows:
            self._discard(row)
        self.rows = []
        for part in parts:
            self._append(part)
        self._show_totals()

    def set_income(self, income_minor: int) -> None:
        self._income = income_minor
        self._show_totals()

    def slices(self) -> tuple[SliceInput, ...]:
        """What is on screen. May raise ``ValidationError``."""
        return tuple(
            validated(
                SliceInput,
                name=row.name.text(),
                percent_bp=row.percent_bp,
                bucket=row.bucket,
                category_ids=row.category_ids,
            )
            for row in self.rows
        )

    def add_row(self) -> None:
        """Start a new share with whatever is still unallocated."""
        taken = {row.name.text().strip().casefold() for row in self.rows}
        number = len(self.rows) + 1
        while f"share {number}" in taken:
            number += 1
        spare = max(0, FULL_ALLOCATION_BP - self.total_bp)
        self._append(
            SliceRead(name=f"Share {number}", percent_bp=spare, bucket=None, category_ids=())
        )
        self._on_change()
        self.rows[-1].name.setFocus()
        self.rows[-1].name.selectAll()

    def _append(self, part: SliceInput | SliceRead) -> None:
        row = _Row(part, self._categories)
        self.rows.append(row)
        line = self._grid.rowCount()
        for column, widget in enumerate(row.widgets):
            self._grid.addWidget(widget, line, column)
        row.slider.valueChanged.connect(lambda value: self._set_percent(row, value * 100))
        # Tenths of a percent: ten basis points each.
        row.box.valueChanged.connect(lambda value: self._set_percent(row, round(value * 10) * 10))
        row.name.textEdited.connect(lambda _text: self.changed.emit())
        row.menu.triggered.connect(lambda action: self._on_tracks(row, action))
        row.remove.clicked.connect(lambda: self._remove(row))

    def _set_percent(self, row: _Row, percent_bp: int) -> None:
        row.percent_bp = percent_bp
        row.show_percent()
        self._on_change()

    def _on_tracks(self, row: _Row, action: QAction) -> None:
        row.on_track_chosen(action)
        self.changed.emit()

    def _remove(self, row: _Row) -> None:
        self.rows.remove(row)
        self._discard(row)
        self._on_change()

    def _discard(self, row: _Row) -> None:
        for widget in row.widgets:
            self._grid.removeWidget(widget)
            widget.hide()
            widget.deleteLater()

    def _on_change(self) -> None:
        self._show_totals()
        self.changed.emit()

    def _show_totals(self) -> None:
        amounts = BudgetService.preview(self._income, [row.percent_bp for row in self.rows])
        for row, amount in zip(self.rows, amounts, strict=True):
            row.amount.setText(format_inr(amount))
            row.remove.setEnabled(len(self.rows) > 1)
        gap = FULL_ALLOCATION_BP - self.total_bp
        text = f"Total {labels.format_bp(self.total_bp)}"
        if gap:
            text += (
                f", {labels.format_bp(abs(gap))} {'left to share out' if gap > 0 else 'too much'}"
            )
        self.total.setText(text)
        set_tone(self.total, "bad" if gap else "good")
