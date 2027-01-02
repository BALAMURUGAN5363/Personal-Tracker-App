"""What the finance planning pages and the health pages have in common."""

from __future__ import annotations

from collections.abc import Callable, Iterable

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from app.core.exceptions import ConfirmationRequiredError, PersonalPulseError
from app.ui.components.confirmation_dialog import confirm
from app.ui.components.summary_card import SummaryCard
from app.ui.dialogs.form_dialog import FormDialog
from app.ui.styles.tokens import Tokens

CARD_COLUMNS = 3


class PlanningPage[S](QWidget):
    """A scrolling column of cards, working with services ``S``. Subclasses fill ``content``."""

    # The message to show, and whether Ctrl+Z can reverse the change.
    changed = Signal(str, bool)
    failed = Signal(str)

    def __init__(self, services: S, tokens: Tokens) -> None:
        super().__init__()
        self._services = services
        self._tokens = tokens
        holder = QWidget()
        holder.setObjectName("scrollContent")
        self.content = QVBoxLayout(holder)
        self.content.setContentsMargins(0, 0, 8, 8)
        self.content.setSpacing(12)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.viewport().setAutoFillBackground(False)
        self.scroll.setWidget(holder)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(self.scroll)

    def set_theme(self, tokens: Tokens) -> None:
        self._tokens = tokens

    # --- Building ---------------------------------------------------------------------

    def _add_cards(self, titles: dict[str, str]) -> dict[str, SummaryCard]:
        cards = {key: SummaryCard(title) for key, title in titles.items()}
        grid = QGridLayout()
        grid.setSpacing(12)
        for index, card in enumerate(cards.values()):
            grid.addWidget(card, index // CARD_COLUMNS, index % CARD_COLUMNS)
        for column in range(CARD_COLUMNS):
            grid.setColumnStretch(column, 1)
        self.content.addLayout(grid)
        return cards

    def _add_section(self, title: str, *buttons: QPushButton) -> QVBoxLayout:
        """A titled card with its buttons on the right. Returns the layout inside it."""
        card = QFrame()
        card.setObjectName("card")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(16, 12, 16, 12)
        layout.setSpacing(10)
        header = QHBoxLayout()
        heading = QLabel(title)
        heading.setObjectName("sectionTitle")
        header.addWidget(heading)
        header.addStretch(1)
        for button in buttons:
            header.addWidget(button)
        layout.addLayout(header)
        self.content.addWidget(card)
        return layout

    @staticmethod
    def _hint(text: str = "") -> QLabel:
        label = QLabel(text)
        label.setObjectName("hint")
        label.setWordWrap(True)
        label.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        return label

    # --- Acting -----------------------------------------------------------------------

    def _open[D: FormDialog](self, dialog: D) -> D:
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.saved.connect(self.changed)
        dialog.open()
        return dialog

    def _run(self, action: Callable[[], object], message: str, *, can_undo: bool = False) -> bool:
        """Do something and report it, or explain why it could not be done."""
        try:
            action()
        except PersonalPulseError as exc:
            self.failed.emit(str(exc))
            return False
        self.changed.emit(message, can_undo)
        return True

    def _attempt(self, action: Callable[[], object]) -> None:
        """Do something that changes no data, and report only a failure."""
        try:
            action()
        except PersonalPulseError as exc:
            self.failed.emit(str(exc))

    def _delete(self, action: Callable[..., None], record_id: int, name: str) -> bool:
        """Run a delete that asks for confirmation first. Returns whether it was done."""
        try:
            action(record_id)
        except ConfirmationRequiredError as question:
            if confirm(self, str(question), "Delete"):
                return self._run(lambda: action(record_id, confirmed=True), f"Deleted “{name}”")
        except PersonalPulseError as exc:
            self.failed.emit(str(exc))
        return False


def button(text: str, action: Callable[[], object], *, primary: bool = False) -> QPushButton:
    made = QPushButton(text)
    if primary:
        made.setObjectName("primary")
    made.clicked.connect(lambda: action())
    return made


def action_row(summary: QWidget, buttons: Iterable[QPushButton]) -> QVBoxLayout:
    """What a table adds up to, then the actions for its selected row."""
    row = QHBoxLayout()
    row.setSpacing(6)
    row.addStretch(1)
    for item in buttons:
        row.addWidget(item)
    layout = QVBoxLayout()
    layout.setSpacing(8)
    layout.addWidget(summary)
    layout.addLayout(row)
    return layout
