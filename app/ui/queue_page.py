"""Shared implementation for the Auto Follow / Auto Unfollow queue pages.

The pages are live views over :class:`~app.core.operation_manager.OperationManager`
and the real rows in ``operation_queue``:

* search by username and filter by status,
* select multiple rows for bulk cancel / bulk remove,
* per-row actions: open profile manually, cancel request, refresh status,
  remove from list, re-prepare a failed operation,
* pause / resume the queue (persisted in ``app_settings``).

Nothing here fabricates a Follow/Unfollow result: while the official connector
declares no authorized capability, new entries stay ``unsupported`` and the
only "execution" available is opening the profile page manually, which is
explicitly not recorded as a follow/unfollow.
"""

from __future__ import annotations

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from app.constants import OPERATION_STATUSES, OperationStatus
from app.context import AppContext
from app.core.operation_manager import TERMINAL_STATUSES, OperationError
from app.core.text_utils import canonical_profile_url
from app.services.operation_query_service import OperationRowDTO
from app.ui.base_page import BasePage
from app.ui.formatting import (
    format_datetime,
    format_score,
    localize_reason,
    ltr_text,
    operation_error_text,
    operation_status_reason,
    or_placeholder,
    status_badge_text,
    status_variant,
)
from app.ui.icons import make_icon
from app.ui.theme import COLORS
from app.ui.widgets import Badge, Banner, Card, TablePanel, badge_cell, repolish


class QueuePage(BasePage):
    OPERATION_TYPE: str = ""
    BANNER_PREFIX: str = ""
    EMPTY_ICON: str = "list"
    IS_UNFOLLOW: bool = False

    _CANCELABLE: tuple[str, ...] = (
        OperationStatus.QUEUED.value,
        OperationStatus.AWAITING_AUTHORIZED_PROVIDER.value,
    )
    _REFRESHABLE: tuple[str, ...] = (
        OperationStatus.QUEUED.value,
        OperationStatus.AWAITING_AUTHORIZED_PROVIDER.value,
        OperationStatus.UNSUPPORTED.value,
    )

    def __init__(self, context: AppContext, parent: QWidget | None = None) -> None:
        super().__init__(context, parent)
        self._rows: list[OperationRowDTO] = []
        self._visible_rows: list[OperationRowDTO] = []
        self._selected_ids: set[int] = set()
        self._building = False
        self._syncing = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)

        self.banner = Banner()
        layout.addWidget(self.banner)

        self._build_controls(layout)

        self.panel = TablePanel()
        self.panel.empty_state.setMinimumHeight(220)
        self.table = self.panel.table
        layout.addWidget(self.panel, 1)

        self.note_label = QLabel()
        self.note_label.setObjectName("muted")
        self.note_label.setWordWrap(True)
        layout.addWidget(self.note_label)

    # ------------------------------------------------------------- UI build
    def _build_controls(self, layout: QVBoxLayout) -> None:
        card = Card(padding=16, spacing=10)
        self.controls_card = card

        header_row = QHBoxLayout()
        header_row.setSpacing(10)
        self.queue_title = QLabel()
        self.queue_title.setObjectName("cardTitle")
        self.queue_title.setWordWrap(False)
        self.paused_badge = Badge("", "warning")
        self.paused_badge.setVisible(False)
        self.pause_button = QPushButton()
        self.pause_button.setObjectName("pauseButton")
        self.pause_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.pause_button.clicked.connect(self._toggle_pause)
        header_row.addWidget(self.queue_title)
        header_row.addWidget(self.paused_badge)
        header_row.addStretch(1)
        header_row.addWidget(self.pause_button)
        card.body.addLayout(header_row)

        self.paused_hint = QLabel()
        self.paused_hint.setObjectName("muted")
        self.paused_hint.setWordWrap(True)
        self.paused_hint.setVisible(False)
        card.body.addWidget(self.paused_hint)

        toolbar = QHBoxLayout()
        toolbar.setSpacing(8)
        self.search_edit = QLineEdit()
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.textChanged.connect(self._on_filter_changed)
        self.filter_label = QLabel()
        self.filter_label.setObjectName("fieldLabel")
        self.status_filter = QComboBox()
        self.status_filter.setMinimumWidth(170)
        self.status_filter.addItem("", "")
        for status in OPERATION_STATUSES:
            self.status_filter.addItem("", status)
        self.status_filter.currentIndexChanged.connect(self._on_filter_changed)
        self.select_all_check = QCheckBox()
        self.select_all_check.setCursor(Qt.CursorShape.PointingHandCursor)
        self.select_all_check.toggled.connect(self._on_select_all_toggled)
        toolbar.addWidget(self.search_edit, 1)
        toolbar.addWidget(self.filter_label)
        toolbar.addWidget(self.status_filter)
        toolbar.addWidget(self.select_all_check)
        card.body.addLayout(toolbar)

        bulk_row = QHBoxLayout()
        bulk_row.setSpacing(8)
        self.bulk_cancel_button = QPushButton()
        self.bulk_cancel_button.setObjectName("bulkButton")
        self.bulk_cancel_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.bulk_cancel_button.setEnabled(False)
        self.bulk_cancel_button.clicked.connect(self._bulk_cancel)
        self.bulk_remove_button = QPushButton()
        self.bulk_remove_button.setObjectName("bulkButton")
        self.bulk_remove_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.bulk_remove_button.setEnabled(False)
        self.bulk_remove_button.clicked.connect(self._bulk_remove)
        bulk_row.addWidget(self.bulk_cancel_button)
        bulk_row.addWidget(self.bulk_remove_button)
        bulk_row.addStretch(1)
        card.body.addLayout(bulk_row)

        self.action_label = QLabel()
        self.action_label.setObjectName("muted")
        self.action_label.setWordWrap(True)
        self.action_label.setVisible(False)
        self.action_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        card.body.addWidget(self.action_label)

        layout.addWidget(card)

    # ---------------------------------------------------------------- data
    def refresh(self) -> None:
        self._rows = self.ctx.operations.list_operations(
            self.OPERATION_TYPE, exclude_removed=True
        )
        self._clear_feedback()
        self._render_static()
        self._render_table()

    def retranslate(self) -> None:
        self.refresh()

    # ------------------------------------------------------------ rendering
    def _render_static(self) -> None:
        tr = self.tr
        prefix = self.BANNER_PREFIX
        if self.ctx.providers.is_operation_supported(self.OPERATION_TYPE):
            self.banner.set_content(
                tr(f"{prefix}.banner.title.supported"),
                tr(f"{prefix}.banner.text.supported"),
                "info",
            )
        else:
            self.banner.set_content(
                tr(f"{prefix}.banner.title.unsupported"),
                tr(f"{prefix}.banner.text.unsupported"),
                "warning",
            )

        self.queue_title.setText(
            tr("queue.title.unfollow" if self.IS_UNFOLLOW else "queue.title.follow")
        )
        self.note_label.setText(
            tr("queue.note.unfollow" if self.IS_UNFOLLOW else "queue.note.follow")
        )

        paused = self.ctx.operation_manager.is_queue_paused(self.OPERATION_TYPE)
        self.paused_badge.set(tr("queue.paused_badge"), "warning")
        self.paused_badge.setVisible(paused)
        self.paused_hint.setText(tr("queue.paused_hint"))
        self.paused_hint.setVisible(paused)
        self.pause_button.setText(tr("queue.resume") if paused else tr("queue.pause"))
        self.pause_button.setIcon(make_icon("play" if paused else "pause", COLORS["text"], 14))

        self._syncing = True
        try:
            self.search_edit.setPlaceholderText(tr("queue.search.placeholder"))
            self.filter_label.setText(tr("queue.filter.label"))
            current_filter = self.status_filter.currentData()
            self.status_filter.setItemText(0, tr("queue.filter.all"))
            for index, status in enumerate(OPERATION_STATUSES, start=1):
                self.status_filter.setItemText(index, tr(f"status.{status}"))
            found = self.status_filter.findData(current_filter)
            self.status_filter.setCurrentIndex(found if found >= 0 else 0)
        finally:
            self._syncing = False

        self.select_all_check.setText(tr("queue.select_all"))
        self.bulk_cancel_button.setText(tr("queue.bulk.cancel"))
        self.bulk_remove_button.setText(tr("queue.bulk.remove"))

    def _render_table(self) -> None:
        tr = self.tr
        translator = self.ctx.translator
        query = self.search_edit.text().strip().lower()
        status_value = self.status_filter.currentData() or ""
        visible = [
            row
            for row in self._rows
            if (not query or query in row.username.lower())
            and (not status_value or row.status == status_value)
        ]
        self._visible_rows = visible

        self._building = True
        try:
            self._selected_ids = set()
            self.select_all_check.blockSignals(True)
            self.select_all_check.setChecked(False)
            self.select_all_check.blockSignals(False)

            table = self.table
            if self.IS_UNFOLLOW:
                header_keys = (
                    "",  # checkbox column
                    "queue.col.username",
                    "queue.col.profile_url",
                    "queue.col.reason_added",
                    "queue.col.added_at",
                    "queue.col.status",
                    "queue.col.actions",
                )
                stretch_col, content_cols, actions_col = 3, [1, 4], 6
            else:
                header_keys = (
                    "",  # checkbox column
                    "queue.col.username",
                    "queue.col.profile_url",
                    "queue.col.score",
                    "queue.col.added_at",
                    "queue.col.status",
                    "queue.col.reason",
                    "queue.col.actions",
                )
                stretch_col, content_cols, actions_col = 6, [1, 3, 4], 7

            table.set_headers([tr(key) if key else "" for key in header_keys])
            table.setup_columns(stretch=stretch_col, contents=content_cols)
            header = table.horizontalHeader()
            header.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
            table.setColumnWidth(0, 46)
            table.setColumnWidth(2, 130)
            header.setSectionResizeMode(5, QHeaderView.ResizeMode.Fixed)
            table.setColumnWidth(5, 168)
            header.setSectionResizeMode(actions_col, QHeaderView.ResizeMode.Fixed)
            table.setColumnWidth(actions_col, 200)

            has_visible = bool(visible)
            self.panel.show_empty(not has_visible)
            if not has_visible:
                table.setRowCount(0)
                if self._rows:
                    self.panel.empty_state.set_content(
                        tr("queue.empty.filtered.title"),
                        tr("queue.empty.filtered.text"),
                        "search",
                    )
                else:
                    empty_title_key = (
                        "queue.empty.unfollow.title" if self.IS_UNFOLLOW else "queue.empty.follow.title"
                    )
                    empty_text_key = (
                        "queue.empty.unfollow.text" if self.IS_UNFOLLOW else "queue.empty.follow.text"
                    )
                    self.panel.empty_state.set_content(
                        tr(empty_title_key), tr(empty_text_key), self.EMPTY_ICON
                    )
            else:
                table.setRowCount(len(visible))
                for row_index, row in enumerate(visible):
                    self._fill_row(table, row_index, row, tr, translator)
                    table.setRowHeight(row_index, 46)
        finally:
            self._building = False
        self._update_bulk_buttons()

    def _fill_row(self, table, row_index: int, row: OperationRowDTO, tr, translator) -> None:
        # Multi-select checkbox
        select_cell = QWidget()
        select_layout = QHBoxLayout(select_cell)
        select_layout.setContentsMargins(0, 0, 0, 0)
        select_layout.setSpacing(0)
        checkbox = QCheckBox()
        checkbox.setCursor(Qt.CursorShape.PointingHandCursor)
        checkbox.toggled.connect(
            lambda checked, op_id=row.id: self._on_row_check(op_id, checked)
        )
        select_layout.addStretch(1)
        select_layout.addWidget(checkbox)
        select_layout.addStretch(1)
        table.setCellWidget(row_index, 0, select_cell)

        table.setItem(
            row_index,
            1,
            table.make_item(ltr_text(f"@{row.username}"), tooltip=row.profile_url or ""),
        )
        table.setItem(
            row_index,
            2,
            table.make_item(ltr_text(or_placeholder(row.profile_url)), tooltip=row.profile_url or ""),
        )
        if self.IS_UNFOLLOW:
            table.setItem(
                row_index,
                3,
                table.make_item(localize_reason(translator, row.reason), tooltip=row.reason or ""),
            )
            table.setItem(row_index, 4, table.make_item(format_datetime(row.created_at)))
            actions_col = 6
        else:
            table.setItem(row_index, 3, table.make_item(format_score(row.relevance_score)))
            table.setItem(row_index, 4, table.make_item(format_datetime(row.created_at)))
            reason_text = operation_status_reason(
                translator,
                row.status,
                result_message=row.result_message,
                error_message=row.error_message,
            )
            reason_raw = row.error_message or row.result_message or reason_text
            table.setItem(
                row_index, 6, table.make_item(reason_text, tooltip=reason_raw)
            )
            actions_col = 7

        status_container = badge_cell(
            status_badge_text(translator, row.status), status_variant(row.status)
        )
        status_container.setToolTip(tr(f"status.{row.status}"))
        table.setCellWidget(row_index, 5, status_container)
        table.setCellWidget(row_index, actions_col, self._build_actions_cell(row, tr))

    def _make_button(self, text: str, object_name: str, tooltip: str, handler) -> QPushButton:
        button = QPushButton(text)
        button.setObjectName(object_name)
        button.setToolTip(tooltip)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.clicked.connect(lambda _checked=False, fn=handler: fn())
        return button

    def _build_actions_cell(self, row: OperationRowDTO, tr) -> QWidget:
        container = QWidget()
        layout = QHBoxLayout(container)
        layout.setContentsMargins(6, 4, 6, 4)
        layout.setSpacing(4)

        layout.addWidget(
            self._make_button(
                tr("action.open_account"),
                "tableActionButton",
                tr("action.open_account.tooltip"),
                lambda: self._open_account(row),
            )
        )
        if row.status in self._CANCELABLE:
            layout.addWidget(
                self._make_button(
                    tr("action.cancel_request"),
                    "tableDangerAction",
                    tr("action.cancel_request.tooltip"),
                    lambda op_id=row.id: self._cancel_one(op_id),
                )
            )
        if row.status in self._REFRESHABLE:
            layout.addWidget(
                self._make_button(
                    tr("action.refresh_status"),
                    "tableActionButton",
                    tr("action.refresh_status.tooltip"),
                    lambda op_id=row.id: self._refresh_one(op_id),
                )
            )
        if row.status == OperationStatus.FAILED.value:
            layout.addWidget(
                self._make_button(
                    tr("action.retry"),
                    "tableWarningAction",
                    tr("action.retry.tooltip"),
                    lambda op_id=row.id: self._retry_one(op_id),
                )
            )
        if row.status in TERMINAL_STATUSES:
            layout.addWidget(
                self._make_button(
                    tr("action.remove_from_queue"),
                    "tableActionButton",
                    tr("action.remove_from_queue.tooltip"),
                    lambda op_id=row.id: self._remove_one(op_id),
                )
            )
        layout.addStretch(1)
        return container

    # ------------------------------------------------------------ selection
    def _row_checkbox(self, row_index: int) -> QCheckBox | None:
        container = self.table.cellWidget(row_index, 0)
        return container.findChild(QCheckBox) if container is not None else None

    def _on_row_check(self, operation_id: int, checked: bool) -> None:
        if self._building:
            return
        if checked:
            self._selected_ids.add(operation_id)
        else:
            self._selected_ids.discard(operation_id)
        all_selected = bool(self._visible_rows) and len(self._selected_ids) == len(self._visible_rows)
        self.select_all_check.blockSignals(True)
        self.select_all_check.setChecked(all_selected)
        self.select_all_check.blockSignals(False)
        self._update_bulk_buttons()

    def _on_select_all_toggled(self, checked: bool) -> None:
        if self._building:
            return
        self._selected_ids = {row.id for row in self._visible_rows} if checked else set()
        for row_index in range(self.table.rowCount()):
            checkbox = self._row_checkbox(row_index)
            if checkbox is not None:
                checkbox.blockSignals(True)
                checkbox.setChecked(checked)
                checkbox.blockSignals(False)
        self._update_bulk_buttons()

    def _update_bulk_buttons(self) -> None:
        by_id = {row.id: row for row in self._visible_rows}
        statuses = [by_id[op_id].status for op_id in self._selected_ids if op_id in by_id]
        self.bulk_cancel_button.setEnabled(any(status in self._CANCELABLE for status in statuses))
        self.bulk_remove_button.setEnabled(any(status in TERMINAL_STATUSES for status in statuses))

    def _selected_rows(self) -> list[OperationRowDTO]:
        return [row for row in self._visible_rows if row.id in self._selected_ids]

    # -------------------------------------------------------------- filters
    def _on_filter_changed(self, *_args) -> None:
        if self._syncing or self._building:
            return
        self._render_table()

    # ------------------------------------------------------------- feedback
    def _set_feedback(self, text: str, error: bool = False) -> None:
        if not text:
            self.action_label.setText("")
            self.action_label.setVisible(False)
            return
        self.action_label.setObjectName("feedbackError" if error else "feedbackSuccess")
        repolish(self.action_label)
        self.action_label.setText(text)
        self.action_label.setVisible(True)

    def _clear_feedback(self) -> None:
        self.action_label.setText("")
        self.action_label.setVisible(False)

    def _finish_action(self, message: str | None = None, error: str | None = None) -> None:
        self.refresh()
        if error:
            self._set_feedback(error, error=True)
        elif message:
            self._set_feedback(message, error=False)

    # --------------------------------------------------------------- actions
    def _open_account(self, row: OperationRowDTO) -> None:
        """Open the profile page manually. This never mutates the database."""
        url = row.profile_url or canonical_profile_url(row.username)
        if not url.startswith("https://www.tiktok.com/@"):
            url = canonical_profile_url(row.username)
        QDesktopServices.openUrl(QUrl(url))
        self._set_feedback(self.tr("queue.feedback.opened"), error=False)

    def _cancel_one(self, operation_id: int) -> None:
        try:
            self.ctx.operation_manager.cancel_operation(operation_id)
        except OperationError as exc:
            self._finish_action(error=operation_error_text(self.ctx.translator, exc.code))
            return
        self._finish_action(message=self.tr("queue.feedback.cancelled"))

    def _refresh_one(self, operation_id: int) -> None:
        try:
            operation = self.ctx.operation_manager.refresh_operation_status(operation_id)
        except OperationError as exc:
            self._finish_action(error=operation_error_text(self.ctx.translator, exc.code))
            return
        self._finish_action(
            message=self.tr("queue.feedback.refreshed", status=self.tr(f"status.{operation.status}"))
        )

    def _retry_one(self, operation_id: int) -> None:
        try:
            operation = self.ctx.operation_manager.retry_operation(operation_id)
        except OperationError as exc:
            self._finish_action(error=operation_error_text(self.ctx.translator, exc.code))
            return
        self._finish_action(
            message=self.tr("queue.feedback.retried", status=self.tr(f"status.{operation.status}"))
        )

    def _remove_one(self, operation_id: int) -> None:
        try:
            self.ctx.operation_manager.remove_from_queue(operation_id)
        except OperationError as exc:
            self._finish_action(error=operation_error_text(self.ctx.translator, exc.code))
            return
        self._finish_action(message=self.tr("queue.feedback.removed"))

    def _bulk_cancel(self) -> None:
        targets = [row.id for row in self._selected_rows() if row.status in self._CANCELABLE]
        if not targets:
            return
        done = 0
        failed = 0
        for operation_id in targets:
            try:
                self.ctx.operation_manager.cancel_operation(operation_id)
                done += 1
            except OperationError:
                failed += 1
        message = (
            self.tr("queue.feedback.bulk", done=done, failed=failed)
            if failed
            else self.tr("queue.feedback.bulk_done", done=done)
        )
        self._finish_action(message=message, error=message if failed else None)

    def _bulk_remove(self) -> None:
        targets = [row.id for row in self._selected_rows() if row.status in TERMINAL_STATUSES]
        if not targets:
            return
        done = 0
        failed = 0
        for operation_id in targets:
            try:
                self.ctx.operation_manager.remove_from_queue(operation_id)
                done += 1
            except OperationError:
                failed += 1
        message = (
            self.tr("queue.feedback.bulk", done=done, failed=failed)
            if failed
            else self.tr("queue.feedback.bulk_done", done=done)
        )
        self._finish_action(message=message, error=message if failed else None)

    def _toggle_pause(self) -> None:
        manager = self.ctx.operation_manager
        paused = manager.is_queue_paused(self.OPERATION_TYPE)
        manager.set_queue_paused(self.OPERATION_TYPE, not paused)
        self.refresh()
        self._set_feedback(
            self.tr("queue.feedback.resumed" if paused else "queue.feedback.paused"),
            error=False,
        )
