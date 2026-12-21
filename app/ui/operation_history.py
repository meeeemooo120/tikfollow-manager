"""Operation History page: every stored operation plus its transition log.

All rows from ``operation_queue`` are shown (including entries the user
removed from a queue view) together with the immutable ``operation_logs``
trail for the selected operation.
"""

from __future__ import annotations

from PySide6.QtWidgets import QHeaderView, QLabel, QVBoxLayout, QWidget

from app.constants import OperationType
from app.context import AppContext
from app.services.operation_query_service import OperationRowDTO
from app.ui.base_page import BasePage
from app.ui.formatting import (
    format_datetime,
    localize_log_detail,
    localize_log_event,
    localize_message,
    ltr_text,
    or_placeholder,
    status_badge_text,
    status_variant,
)
from app.ui.widgets import Card, DataTable, TablePanel, badge_cell


class OperationHistoryPage(BasePage):
    TITLE_KEY = "nav.history"
    SUBTITLE_KEY = "page.history.subtitle"

    _HEADER_KEYS = (
        "history.col.type",
        "history.col.username",
        "history.col.created_at",
        "history.col.executed_at",
        "history.col.provider",
        "history.col.status",
        "history.col.result",
        "history.col.error",
    )
    _LOG_HEADER_KEYS = (
        "history.logs.col.time",
        "history.logs.col.event",
        "history.logs.col.previous",
        "history.logs.col.new",
        "history.logs.col.details",
    )

    def __init__(self, context: AppContext, parent: QWidget | None = None) -> None:
        super().__init__(context, parent)
        self._rows: list[OperationRowDTO] = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)

        self.panel = TablePanel()
        self.panel.empty_state.setMinimumHeight(250)
        self.table = self.panel.table
        layout.addWidget(self.panel, 1)

        self.logs_card = Card(padding=16, spacing=8)
        self.logs_title = QLabel()
        self.logs_title.setObjectName("cardTitle")
        self.logs_title.setWordWrap(True)
        self.logs_hint = QLabel()
        self.logs_hint.setObjectName("muted")
        self.logs_hint.setWordWrap(True)
        self.logs_table = DataTable()
        self.logs_table.setMinimumHeight(140)
        self.logs_table.setMaximumHeight(220)
        self.logs_card.body.addWidget(self.logs_title)
        self.logs_card.body.addWidget(self.logs_hint)
        self.logs_card.body.addWidget(self.logs_table)
        layout.addWidget(self.logs_card)

        self.note_label = QLabel()
        self.note_label.setObjectName("muted")
        self.note_label.setWordWrap(True)
        layout.addWidget(self.note_label)

        self.table.itemSelectionChanged.connect(self._on_selection_changed)

    # ---------------------------------------------------------------- data
    def refresh(self) -> None:
        self._rows = self.ctx.operations.list_operations()
        self._render()

    def retranslate(self) -> None:
        self.refresh()

    # ------------------------------------------------------------- render
    def _render(self) -> None:
        tr = self.tr
        translator = self.ctx.translator
        table = self.table
        table.set_headers([tr(key) for key in self._HEADER_KEYS])
        table.setup_columns(stretch=6, contents=[1, 2, 3, 4])
        # Fixed widths for badge columns so badges are never clipped when the
        # language (and therefore the badge text) changes.
        header = table.horizontalHeader()
        for column, width in ((0, 122), (5, 172)):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Fixed)
            table.setColumnWidth(column, width)
        header.setSectionResizeMode(7, QHeaderView.ResizeMode.Interactive)
        table.setColumnWidth(7, 165)

        self.logs_title.setText(tr("history.logs.title"))
        self.note_label.setText(tr("history.note"))
        self._render_logs_headers()

        has_rows = bool(self._rows)
        self.panel.show_empty(not has_rows)
        table.blockSignals(True)
        if not has_rows:
            table.setRowCount(0)
            table.blockSignals(False)
            self.panel.empty_state.set_content(
                tr("history.empty.title"), tr("history.empty.text"), "history"
            )
            self._show_logs_hint(tr("history.logs.hint"))
            return

        table.setRowCount(len(self._rows))
        for index, row in enumerate(self._rows):
            type_variant = "teal" if row.operation_type == OperationType.FOLLOW.value else "warning"
            table.setCellWidget(
                index, 0, badge_cell(tr(f"operation.{row.operation_type}"), type_variant)
            )
            table.setItem(index, 1, table.make_item(ltr_text(f"@{row.username}")))
            table.setItem(index, 2, table.make_item(format_datetime(row.created_at)))
            table.setItem(
                index,
                3,
                table.make_item(format_datetime(row.completed_at or row.started_at)),
            )
            table.setItem(
                index, 4, table.make_item(ltr_text(or_placeholder(row.source_provider)))
            )
            status_container = badge_cell(
                status_badge_text(translator, row.status), status_variant(row.status)
            )
            status_container.setToolTip(tr(f"status.{row.status}"))
            table.setCellWidget(index, 5, status_container)
            table.setItem(
                index,
                6,
                table.make_item(
                    localize_message(translator, row.result_message),
                    tooltip=row.result_message or "",
                ),
            )
            table.setItem(
                index,
                7,
                table.make_item(
                    localize_message(translator, row.error_message),
                    tooltip=row.error_message or "",
                ),
            )
        table.blockSignals(False)

        # Auto-select the newest operation so its transition log is visible.
        table.setCurrentCell(0, 0)
        if not table.selectionModel().selectedRows():
            self._render_logs_for_row(0)

    def _render_logs_headers(self) -> None:
        self.logs_table.set_headers([self.tr(key) for key in self._LOG_HEADER_KEYS])
        self.logs_table.setup_columns(stretch=4, contents=[0, 1])
        header = self.logs_table.horizontalHeader()
        for column in (2, 3):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Fixed)
            self.logs_table.setColumnWidth(column, 140)

    # ------------------------------------------------------------- log panel
    def _on_selection_changed(self) -> None:
        selected = self.table.selectionModel().selectedRows()
        if not selected:
            self._show_logs_hint(self.tr("history.logs.hint"))
            return
        row_index = selected[0].row()
        if row_index < 0 or row_index >= len(self._rows):
            self._show_logs_hint(self.tr("history.logs.hint"))
            return
        self._render_logs_for_row(row_index)

    def _show_logs_hint(self, text: str) -> None:
        self.logs_table.setRowCount(0)
        self.logs_table.setVisible(False)
        self.logs_hint.setText(text)
        self.logs_hint.setVisible(True)

    def _render_logs_for_row(self, row_index: int) -> None:
        tr = self.tr
        operation = self._rows[row_index]
        logs = self.ctx.operations.list_operation_logs(operation.id)
        if not logs:
            self._show_logs_hint(tr("history.logs.empty"))
            return

        self.logs_hint.setVisible(False)
        self.logs_table.setVisible(True)
        table = self.logs_table
        self._render_logs_headers()
        table.setRowCount(len(logs))
        for index, log in enumerate(logs):
            table.setItem(index, 0, table.make_item(format_datetime(log.created_at)))
            table.setItem(index, 1, table.make_item(localize_log_event(self.ctx.translator, log.event_type)))
            table.setItem(
                index,
                2,
                table.make_item(
                    status_badge_text(self.ctx.translator, log.previous_status)
                    if log.previous_status
                    else "—",
                    tooltip=tr(f"status.{log.previous_status}") if log.previous_status else "",
                ),
            )
            table.setItem(
                index,
                3,
                table.make_item(
                    status_badge_text(self.ctx.translator, log.new_status)
                    if log.new_status
                    else "—",
                    tooltip=tr(f"status.{log.new_status}") if log.new_status else "",
                ),
            )
            details_text = localize_log_detail(self.ctx.translator, log.details)
            table.setItem(index, 4, table.make_item(details_text, tooltip=log.details or ""))
            table.setRowHeight(index, 38)
