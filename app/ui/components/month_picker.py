"""Steps through calendar months."""

from __future__ import annotations

from datetime import date

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QWidget

from app.core.date_utils import add_months
from app.ui.labels import format_month


class MonthPicker(QWidget):
    month_changed = Signal()

    def __init__(self) -> None:
        super().__init__()
        self._chosen: date | None = None
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        self.back = QPushButton("‹")
        self.forward = QPushButton("›")
        for button, name in ((self.back, "Previous month"), (self.forward, "Next month")):
            button.setToolTip(name)
            button.setAccessibleName(name)
        self.label = QLabel()
        self.label.setObjectName("strong")
        self.label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.label.setMinimumWidth(130)
        self.today = QPushButton("This month")
        for widget in (self.today, self.back, self.label, self.forward):
            layout.addWidget(widget)
        self.back.clicked.connect(lambda: self.set_month(add_months(self.month(), -1)))
        self.forward.clicked.connect(lambda: self.set_month(add_months(self.month(), 1)))
        self.today.clicked.connect(lambda: self.set_month(date.today()))
        self._show()

    def month(self) -> date:
        """The first day of the chosen month, which follows the calendar until changed."""
        return self._chosen or date.today().replace(day=1)

    def set_month(self, day: date) -> None:
        month = day.replace(day=1)
        self._chosen = None if month == date.today().replace(day=1) else month
        self._show()
        self.month_changed.emit()

    def _show(self) -> None:
        self.label.setText(format_month(self.month()))
        self.today.setVisible(self._chosen is not None)
