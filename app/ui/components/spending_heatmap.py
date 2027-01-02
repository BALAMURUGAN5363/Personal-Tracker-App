"""A calendar of daily spending, where a stronger colour means more was spent."""

from __future__ import annotations

import math
from collections.abc import Sequence
from datetime import date

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QHelpEvent, QPainter, QPaintEvent, QPen
from PySide6.QtWidgets import QToolTip, QWidget

from app.core.money_utils import format_compact, format_inr
from app.schemas.comparison import DaySpending
from app.ui.components.chart_widget import ChartCard
from app.ui.labels import WEEKDAYS, format_date
from app.ui.styles.tokens import Tokens

ROW_HEIGHT = 40
HEADER_HEIGHT = 22
GAP = 2
# The palest shade still differs from a day without spending.
MIN_STRENGTH = 0.14
_INKS = ("#1b2027", "#ffffff")


def strength(amount_minor: int, highest_minor: int) -> float:
    """How strong the colour is, from 0 to 1.

    It follows the square root, so that one rent payment does not wash out every other day.
    """
    if amount_minor <= 0 or highest_minor <= 0:
        return 0.0
    return MIN_STRENGTH + (1 - MIN_STRENGTH) * math.sqrt(amount_minor / highest_minor)


def _mix(low: QColor, high: QColor, share: float) -> QColor:
    def part(a: float, b: float) -> float:
        return a + (b - a) * share

    return QColor.fromRgbF(
        part(low.redF(), high.redF()),
        part(low.greenF(), high.greenF()),
        part(low.blueF(), high.blueF()),
    )


def _luminance(colour: QColor) -> float:
    def linear(value: float) -> float:
        return value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4

    red, green, blue = (linear(v) for v in (colour.redF(), colour.greenF(), colour.blueF()))
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def _readable_on(background: QColor) -> QColor:
    """Whichever ink has more contrast."""

    def contrast(ink: str) -> float:
        light, dark = sorted((_luminance(QColor(ink)), _luminance(background)), reverse=True)
        return (light + 0.05) / (dark + 0.05)

    return QColor(max(_INKS, key=contrast))


class _Calendar(QWidget):
    """Weeks from top to bottom, Monday to Sunday across."""

    def __init__(self, tokens: Tokens) -> None:
        super().__init__()
        self.tokens = tokens
        self.days: Sequence[DaySpending] = []
        self.highest = 0

    def set_days(self, days: Sequence[DaySpending], highest: int) -> None:
        self.days, self.highest = days, highest
        self.setFixedHeight(HEADER_HEIGHT + ROW_HEIGHT * self._weeks())
        self.setAccessibleName("Daily spending calendar")
        self.update()

    def _weeks(self) -> int:
        return (self._offset() + len(self.days) + 6) // 7 if self.days else 0

    def _offset(self) -> int:
        return self.days[0].day.weekday() if self.days else 0

    def cell(self, index: int) -> QRectF:
        row, column = divmod(index + self._offset(), 7)
        width = self.width() / 7
        return QRectF(
            column * width, HEADER_HEIGHT + row * ROW_HEIGHT, width - GAP, ROW_HEIGHT - GAP
        )

    def day_at(self, point: QPointF) -> DaySpending | None:
        return next((d for i, d in enumerate(self.days) if self.cell(i).contains(point)), None)

    def event(self, event: QEvent) -> bool:
        if event.type() is QEvent.Type.ToolTip and isinstance(event, QHelpEvent):
            day = self.day_at(QPointF(event.pos()))
            if day is None:
                QToolTip.hideText()
            else:
                QToolTip.showText(event.globalPos(), describe(day), self)
            return True
        return super().event(event)

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        small = QFont(self.font())
        small.setPixelSize(11)
        painter.setFont(small)
        muted = QColor(self.tokens.text_muted)
        painter.setPen(muted)
        width = self.width() / 7
        for column, name in enumerate(WEEKDAYS):
            box = QRectF(column * width, 0, width - GAP, HEADER_HEIGHT)
            painter.drawText(box, Qt.AlignmentFlag.AlignCenter, name[:3])
        surface, full = QColor(self.tokens.surface), QColor(self.tokens.spending)
        for index, day in enumerate(self.days):
            box = self.cell(index)
            share = strength(day.amount_minor, self.highest)
            fill = _mix(surface, full, share)
            painter.setPen(Qt.PenStyle.NoPen if share else QPen(QColor(self.tokens.border), 1))
            painter.setBrush(fill)
            painter.drawRoundedRect(box.adjusted(0.5, 0.5, -0.5, -0.5), 4, 4)
            painter.setPen(_readable_on(fill) if share else muted)
            inner = box.adjusted(6, 3, -6, -3)
            painter.drawText(inner, _TOP_LEFT, _day_name(day.day, first=index == 0))
            if share:
                painter.drawText(inner, _BOTTOM_RIGHT, format_compact(_whole(day.amount_minor)))


_TOP_LEFT = Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft
_BOTTOM_RIGHT = Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignRight


def _whole(amount_minor: int) -> int:
    """To the nearest rupee, and at least one, to fit in a cell."""
    return max(100, (amount_minor + 50) // 100 * 100)


def _day_name(day: date, *, first: bool) -> str:
    return f"{day.day} {day:%b}" if first or day.day == 1 else str(day.day)


def describe(day: DaySpending) -> str:
    title = f"{WEEKDAYS[day.day.weekday()]}, {format_date(day.day)}"
    if day.is_future and not day.amount_minor:
        return f"{title}\nStill to come"
    return f"{title}\nSpent: {format_inr(day.amount_minor)}"


class SpendingHeatmap(ChartCard):
    def __init__(self, tokens: Tokens) -> None:
        super().__init__("Spending by day", "No spending in this period")
        self.calendar = _Calendar(tokens)
        self._stack.addWidget(self.calendar)

    def set_days(self, days: Sequence[DaySpending], highest: int) -> None:
        self.calendar.set_days(days, highest)
        self._show(self.calendar if highest else None)

    def set_theme(self, tokens: Tokens) -> None:
        self.calendar.tokens = tokens
        self.calendar.update()
