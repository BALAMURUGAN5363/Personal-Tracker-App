"""A small table of records that is as tall as its rows, for use inside a scrolling page."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QKeyEvent, QResizeEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QLabel,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

ROW_HEIGHT = 34
EMPTY_HEIGHT = 110


@dataclass(frozen=True, slots=True)
class TableColumn[R]:
    header: str
    width: int
    text: Callable[[R], str]
    is_amount: bool = False
    # A tone from ``labels`` colours the cell.
    tone: Callable[[R], str | None] | None = None


class RecordTable[R](QTableWidget):
    """Shows ``records`` one per row. The first column takes any spare width."""

    selection_changed = Signal()
    activated_row = Signal()

    def __init__(
        self,
        columns: Sequence[TableColumn[R]],
        empty_text: str,
        *,
        multiple: bool = False,
        max_rows: int = 12,
    ) -> None:
        super().__init__(0, len(columns))
        self._columns = columns
        self._records: list[R] = []
        self._max_rows = max_rows
        self.tones: dict[str, str] = {}
        self.setHorizontalHeaderLabels([column.header for column in columns])
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        mode = QAbstractItemView.SelectionMode
        self.setSelectionMode(mode.ExtendedSelection if multiple else mode.SingleSelection)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setAlternatingRowColors(True)
        self.setShowGrid(False)
        self.setWordWrap(False)
        self.setTabKeyNavigation(False)
        self.verticalHeader().hide()
        self.verticalHeader().setDefaultSectionSize(ROW_HEIGHT)
        header = self.horizontalHeader()
        header.setHighlightSections(False)
        for index, column in enumerate(columns):
            self.setColumnWidth(index, column.width)
            self.horizontalHeaderItem(index).setTextAlignment(_alignment(column))

        self.empty = QLabel(empty_text, self)
        self.empty.setObjectName("hint")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty.setWordWrap(True)
        overlay = QVBoxLayout(self)
        overlay.setContentsMargins(16, ROW_HEIGHT, 16, 0)
        overlay.addWidget(self.empty)
        self.itemSelectionChanged.connect(self.selection_changed)
        self.doubleClicked.connect(lambda _index: self.activated_row.emit())
        self._fit()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.activated_row.emit()
        else:
            super().keyPressEvent(event)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        others = sum(column.width for column in self._columns[1:])
        self.setColumnWidth(0, max(self._columns[0].width, self.viewport().width() - others))

    @property
    def records(self) -> list[R]:
        return list(self._records)

    def set_records(self, records: Sequence[R], key: Callable[[R], object]) -> None:
        """Replace the rows, keeping the selection on the same records."""
        chosen = {key(record) for record in self.selected()}
        self.blockSignals(True)
        self.clearSelection()
        self._records = list(records)
        self.setRowCount(len(self._records))
        for row, record in enumerate(self._records):
            for index, column in enumerate(self._columns):
                text = column.text(record)
                item = QTableWidgetItem(text)
                item.setToolTip(text)
                item.setTextAlignment(_alignment(column))
                tone = column.tone(record) if column.tone else None
                if tone in self.tones:
                    item.setForeground(QColor(self.tones[tone]))
                self.setItem(row, index, item)
        if chosen:
            flags = self.selectionModel().SelectionFlag
            for row, record in enumerate(self._records):
                if key(record) in chosen:
                    self.selectionModel().select(
                        self.model().index(row, 0), flags.Select | flags.Rows
                    )
        self.blockSignals(False)
        self.empty.setVisible(not self._records)
        self._fit()
        self.selection_changed.emit()

    def selected(self) -> list[R]:
        rows = sorted(index.row() for index in self.selectionModel().selectedRows())
        return [self._records[row] for row in rows if row < len(self._records)]

    def current(self) -> R | None:
        chosen = self.selected()
        return chosen[0] if len(chosen) == 1 else None

    def cell(self, row: int, header: str) -> str:
        names = [column.header for column in self._columns]
        return self.item(row, names.index(header)).text()

    def _fit(self) -> None:
        shown = min(len(self._records), self._max_rows)
        body = shown * ROW_HEIGHT if shown else EMPTY_HEIGHT - ROW_HEIGHT
        # Header, borders and room for a sideways scroll bar in a narrow window.
        self.setFixedHeight(ROW_HEIGHT + body + 22)


def _alignment(column: TableColumn) -> Qt.AlignmentFlag:
    side = Qt.AlignmentFlag.AlignRight if column.is_amount else Qt.AlignmentFlag.AlignLeft
    return side | Qt.AlignmentFlag.AlignVCenter
