"""Steps through calendar months, quarters or years."""

from __future__ import annotations

from datetime import date

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QWidget

from app.core.date_utils import add_months, quarter_range
from app.ui.labels import format_month


class MonthPicker(QWidget):
    month_changed = Signal()

    _unit = "month"
    _months = 1

    def __init__(self, chosen: date | None = None) -> None:
        super().__init__()
        self._chosen = self._first(chosen) if chosen else None
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        self.back = QPushButton("‹")
        self.forward = QPushButton("›")
        for button, name in (
            (self.back, f"Previous {self._unit}"),
            (self.forward, f"Next {self._unit}"),
        ):
            button.setToolTip(name)
            button.setAccessibleName(name)
        self.label = QLabel()
        self.label.setObjectName("strong")
        self.label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.label.setMinimumWidth(130)
        self.today = QPushButton(f"This {self._unit}")
        for widget in (self.today, self.back, self.label, self.forward):
            layout.addWidget(widget)
        self.back.clicked.connect(lambda: self._step(-1))
        self.forward.clicked.connect(lambda: self._step(1))
        self.today.clicked.connect(lambda: self.set_month(date.today()))
        self._show()

    def month(self) -> date:
        """The first day of the chosen month, which follows the calendar until changed."""
        return self._chosen or self._first(date.today())

    def set_month(self, day: date) -> None:
        first = self._first(day)
        self._chosen = None if first == self._first(date.today()) else first
        self._show()
        self.month_changed.emit()

    def _step(self, count: int) -> None:
        self.set_month(add_months(self.month(), count * self._months))

    def _first(self, day: date) -> date:
        return day.replace(day=1)

    def _name(self, first: date) -> str:
        return format_month(first)

    def _show(self) -> None:
        self.label.setText(self._name(self.month()))
        self.today.setVisible(self._chosen is not None)


class QuarterPicker(MonthPicker):
    """``month`` is the first of the quarter's three."""

    _unit = "quarter"
    _months = 3

    def _first(self, day: date) -> date:
        return quarter_range(day).start

    def _name(self, first: date) -> str:
        return f"{first:%b} – {add_months(first, 2):%b %Y}"


class YearPicker(MonthPicker):
    """``month`` is January."""

    _unit = "year"
    _months = 12

    def _first(self, day: date) -> date:
        return date(day.year, 1, 1)

    def _name(self, first: date) -> str:
        return str(first.year)
