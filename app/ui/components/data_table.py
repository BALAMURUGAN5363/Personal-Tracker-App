"""The transaction table. Rows are read in batches as the user scrolls."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QPersistentModelIndex, Qt
from PySide6.QtWidgets import QAbstractItemView, QHeaderView, QTableView

from app.core.constants import TransactionStatus
from app.core.money_utils import format_inr
from app.schemas.finance import TransactionFilter, TransactionPage, TransactionRead
from app.services.finance.transaction_service import PAGE_SIZE, TransactionService
from app.ui import labels

type _Index = QModelIndex | QPersistentModelIndex


def _amount(value: int | None) -> str:
    return "" if value is None else format_inr(value)


def _title(row: TransactionRead) -> str:
    text = row.title
    if row.is_recurring:
        text += " ↻"
    if row.status is not TransactionStatus.COMPLETED:
        text += f" ({row.status.value})"
    return text


_COLUMNS: list[tuple[str, int, Callable[[TransactionRead], str]]] = [
    ("Date", 118, lambda row: labels.format_date(row.transaction_date)),
    ("Description", 170, _title),
    ("Inflow", 115, lambda row: _amount(row.inflow_minor)),
    ("Outflow", 115, lambda row: _amount(row.outflow_minor)),
    ("Transfer", 115, lambda row: _amount(row.transfer_minor)),
    ("Category", 155, lambda row: row.category_name or ""),
    ("Account", 200, labels.place),
    ("Classification", 190, labels.classification),
    ("Merchant", 120, lambda row: row.merchant or ""),
]
HEADERS = [name for name, _, _ in _COLUMNS]
_AMOUNTS = {HEADERS.index(name) for name in ("Inflow", "Outflow", "Transfer")}


class TransactionTableModel(QAbstractTableModel):
    def __init__(self, service: TransactionService) -> None:
        super().__init__()
        self._service = service
        self._filters = TransactionFilter()
        self._rows: list[TransactionRead] = []
        self.page: TransactionPage | None = None

    def load(self, filters: TransactionFilter) -> None:
        """Start again from the first batch. Raises before changing anything on failure."""
        page = self._service.search(filters)
        self.beginResetModel()
        self._filters = filters
        self._rows = list(page.rows)
        self.page = page
        self.endResetModel()

    def row(self, number: int) -> TransactionRead:
        return self._rows[number]

    @property
    def total_count(self) -> int:
        return self.page.total_count if self.page else 0

    def rowCount(self, parent: _Index = QModelIndex()) -> int:  # noqa: B008
        return 0 if parent.isValid() else len(self._rows)

    def columnCount(self, parent: _Index = QModelIndex()) -> int:  # noqa: B008
        return 0 if parent.isValid() else len(_COLUMNS)

    def canFetchMore(self, parent: _Index) -> bool:
        return not parent.isValid() and len(self._rows) < self.total_count

    def fetchMore(self, parent: _Index) -> None:
        if parent.isValid():
            return
        start = len(self._rows)
        more = self._service.search(self._filters, offset=start, limit=PAGE_SIZE).rows
        if more:
            self.beginInsertRows(QModelIndex(), start, start + len(more) - 1)
            self._rows += more
            self.endInsertRows()

    def headerData(
        self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole
    ) -> Any:
        if orientation is not Qt.Orientation.Horizontal:
            return None
        if role == Qt.ItemDataRole.DisplayRole:
            return HEADERS[section]
        if role == Qt.ItemDataRole.TextAlignmentRole:
            return _alignment(section)
        return None

    def data(self, index: _Index, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        if not index.isValid():
            return None
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole):
            return _COLUMNS[index.column()][2](self._rows[index.row()])
        if role == Qt.ItemDataRole.TextAlignmentRole:
            return _alignment(index.column())
        return None


def _alignment(column: int) -> Qt.AlignmentFlag:
    side = Qt.AlignmentFlag.AlignRight if column in _AMOUNTS else Qt.AlignmentFlag.AlignLeft
    return side | Qt.AlignmentFlag.AlignVCenter


class TransactionTable(QTableView):
    def __init__(self, model: TransactionTableModel) -> None:
        super().__init__()
        self._model = model
        self.setModel(model)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setAlternatingRowColors(True)
        self.setShowGrid(False)
        self.setWordWrap(False)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.verticalHeader().hide()
        self.verticalHeader().setDefaultSectionSize(34)
        header = self.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setHighlightSections(False)
        for column, (_, width, _) in enumerate(_COLUMNS):
            self.setColumnWidth(column, width)

    def selected(self) -> list[TransactionRead]:
        return [self._model.row(index.row()) for index in self.selectionModel().selectedRows()]
