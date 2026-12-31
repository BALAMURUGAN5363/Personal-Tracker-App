"""A single headline figure."""

from __future__ import annotations

from PySide6.QtWidgets import QFrame, QLabel, QSizePolicy, QVBoxLayout, QWidget


def set_negative(label: QLabel, negative: bool) -> None:
    """Colour a figure as a deficit. The minus sign carries the meaning on its own too."""
    label.setProperty("negative", negative)
    label.style().unpolish(label)
    label.style().polish(label)


def set_tone(widget: QWidget, tone: str | None) -> None:
    """Colour a label or bar as good, info, warn or bad. The text must say so as well."""
    widget.setProperty("tone", tone or "")
    widget.style().unpolish(widget)
    widget.style().polish(widget)


class SummaryCard(QFrame):
    def __init__(self, title: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("card")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(2)
        self.title = QLabel(title)
        self.title.setObjectName("cardTitle")
        self.value = QLabel()
        self.value.setObjectName("cardValue")
        self.caption = QLabel()
        self.caption.setObjectName("cardCaption")
        # A long caption is cut short rather than widening the whole page.
        self.caption.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        for label in (self.title, self.value, self.caption):
            layout.addWidget(label)

    def show_value(self, text: str, caption: str = "", *, negative: bool = False) -> None:
        self.value.setText(text)
        self.caption.setText(caption)
        self.caption.setToolTip(caption)
        set_negative(self.value, negative)
