"""What was added, changed and deleted, newest first."""

from __future__ import annotations

from app import labels
from app.schemas.system import AuditChange, AuditRead
from app.services.system import SystemServices
from app.services.system.settings_service import PAGE_SIZE
from app.ui.components.inputs import ChoiceBox
from app.ui.components.record_table import RecordTable, TableColumn
from app.ui.pages.planning_page import action_row, button
from app.ui.pages.tabbed_page import SystemView
from app.ui.styles.tokens import Tokens

_COLUMNS: list[TableColumn[AuditRead]] = [
    TableColumn("Record", 200, lambda r: r.name or f"No. {r.entity_id}"),
    TableColumn("When", 160, lambda r: labels.format_moment(r.created_at)),
    TableColumn("Action", 90, lambda r: labels.AUDIT_ACTION[r.action]),
    TableColumn("Kind", 180, lambda r: labels.humanize(r.entity_type)),
    TableColumn(
        "Fields", 260, lambda r: ", ".join(labels.humanize(c.field).lower() for c in r.changes)
    ),
]
_CHANGES: list[TableColumn[AuditChange]] = [
    TableColumn("Field", 200, lambda c: labels.humanize(c.field)),
    TableColumn("Before", 290, lambda c: c.old),
    TableColumn("After", 290, lambda c: c.new),
]


class AuditView(SystemView[SystemServices]):
    def __init__(self, services: SystemServices, tokens: Tokens) -> None:
        super().__init__(services, tokens)
        self._offset = 0
        self.kind = ChoiceBox(any_label="All kinds")
        self.kind.setMinimumContentsLength(18)
        self.kind.setAccessibleName("Kind of record")
        self.action = ChoiceBox(labels.options(labels.AUDIT_ACTION), any_label="All actions")
        self.action.setAccessibleName("Action")
        section = self._add_section("Changes", self.kind, self.action)
        self.table = RecordTable(_COLUMNS, "No changes yet")
        self.newer_button = button("Newer", lambda: self._move(-PAGE_SIZE))
        self.older_button = button("Older", lambda: self._move(PAGE_SIZE))
        self.position = self._hint()
        section.addWidget(self.table)
        section.addLayout(action_row(self.position, (self.newer_button, self.older_button)))
        details = self._add_section("Selected change")
        self.changes = RecordTable(_CHANGES, "Select a change to see what was different")
        details.addWidget(self.changes)
        self.content.addStretch(1)
        self.kind.currentIndexChanged.connect(self._on_filter)
        self.action.currentIndexChanged.connect(self._on_filter)
        self.table.selection_changed.connect(self._show_changes)

    def refresh(self) -> None:
        settings = self._services.settings
        self.kind.set_options([(labels.humanize(name), name) for name in settings.audited_types()])
        page = settings.audit_log(
            entity_type=self.kind.value(), action=self.action.value(), offset=self._offset
        )
        self.table.set_records(page.rows, key=lambda row: row.id)
        last = self._offset + len(page.rows)
        self.position.setText(
            f"{self._offset + 1:,} to {last:,} of {page.total_count:,}" if page.rows else ""
        )
        self.newer_button.setEnabled(self._offset > 0)
        self.older_button.setEnabled(last < page.total_count)

    def _on_filter(self) -> None:
        self._offset = 0
        self.refresh()

    def _move(self, step: int) -> None:
        self._offset = max(0, self._offset + step)
        self.refresh()

    def _show_changes(self) -> None:
        row = self.table.current()
        self.changes.set_records(row.changes if row else (), key=lambda change: change.field)
