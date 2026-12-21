"""UI tests for Phase 3: queue actions, dialogs, discover buttons, logs panel."""

from __future__ import annotations

from PySide6.QtWidgets import QCheckBox, QDialog, QPushButton

from app.constants import SettingKey
from app.core.i18n import Translator
from app.core.operation_manager import ExecutionOutcome
from app.database.models import DiscoveredAccount
from app.ui.dialogs import (
    CUSTOM_REASON_VALUE,
    PRESET_UNFOLLOW_REASONS,
    UnfollowReasonDialog,
)
from app.ui.formatting import ltr_text

FOLLOW_HEADER_KEYS = (
    "",
    "queue.col.username",
    "queue.col.profile_url",
    "queue.col.score",
    "queue.col.added_at",
    "queue.col.status",
    "queue.col.reason",
    "queue.col.actions",
)


def _account(context, username: str, *, score: float = 80.0, classification: str = "high") -> int:
    with context.database.session() as session:
        account = DiscoveredAccount(
            username=username,
            display_name=username.split(".")[0].title(),
            profile_url=f"https://www.tiktok.com/@{username}",
            relevance_score=score,
            classification=classification,
            discovery_keyword="Follow Back",
        )
        session.add(account)
        session.flush()
        return account.id


def _authorize(context, operation_type: str = "follow") -> None:
    from sqlalchemy import select

    from app.database.models import DataSource, ProviderCapability

    with context.database.session() as session:
        capability = session.scalar(
            select(ProviderCapability).where(
                ProviderCapability.provider_name == "official_tiktok",
                ProviderCapability.capability_name == operation_type,
            )
        )
        assert capability is not None
        capability.is_supported = True
        capability.authorization_status = "authorized"
        source = session.scalar(select(DataSource).where(DataSource.source_name == "official_tiktok"))
        assert source is not None
        source.authorization_status = "authorized"


def _row_by_username(table, column: int, username: str) -> int:
    target = f"@{username}"
    for row in range(table.rowCount()):
        item = table.item(row, column)
        if item is not None and item.text().replace("\u200e", "") == target:
            return row
    raise AssertionError(f"username @{username} not found in table column {column}")


def _cell_badge_text(table, row: int, column: int) -> str:
    from app.ui.widgets import Badge

    container = table.cellWidget(row, column)
    assert container is not None, f"no badge cell widget at ({row}, {column})"
    badge = container.findChild(Badge)
    assert badge is not None
    return badge.text()


def _row_buttons(page, row: int) -> list[QPushButton]:
    actions_col = 6 if page.IS_UNFOLLOW else 7
    container = page.table.cellWidget(row, actions_col)
    assert container is not None, f"no actions cell at row {row}"
    return list(container.findChildren(QPushButton))


def _result_buttons(page, row: int) -> list[QPushButton]:
    container = page.results_table.cellWidget(row, 7)
    assert container is not None, f"no result actions cell at row {row}"
    return list(container.findChildren(QPushButton))


def _row_username(page, row: int) -> str:
    return page.table.item(row, 1).text().replace("\u200e", "")


# ------------------------------------------------------- discover -> queues
def test_discover_add_follow_button_creates_unsupported_operation(window, context, qapp):
    _account(context, "alice.fb", score=90.0)
    _account(context, "bob.store", score=70.0, classification="medium")
    tr = context.translator.tr

    window.navigate(1)
    qapp.processEvents()
    page = window.pages[1]
    assert page.results_table.columnCount() == 8
    assert page.results_table.horizontalHeaderItem(7).text() == tr("discover.results.col.actions")

    row = _row_by_username(page.results_table, 0, "alice.fb")
    follow_button, unfollow_button = _result_buttons(page, row)
    assert follow_button.objectName() == "tableFollowAction"
    assert unfollow_button.objectName() == "tableUnfollowAction"
    assert follow_button.text() == tr("action.add_follow")
    assert unfollow_button.text() == tr("action.add_unfollow")
    assert follow_button.toolTip() == tr("action.add_follow.tooltip")

    follow_button.click()
    qapp.processEvents()

    assert page.results_feedback.isVisible()
    assert page.results_feedback.objectName() == "feedbackSuccess"
    assert page.results_feedback.text() == tr(
        "discover.action.added",
        username=ltr_text("@alice.fb"),
        queue=tr("queue.name.follow"),
        status=tr("status.unsupported"),
    )
    operations = context.operations.list_operations("follow")
    assert len(operations) == 1
    operation = operations[0]
    assert operation.username == "alice.fb"
    assert operation.status == "unsupported"
    assert operation.operation_type == "follow"
    assert operation.reason == "reason.added_from_discovery"
    assert operation.source_provider == "official_tiktok"
    logs = context.operations.list_operation_logs(operation.id)
    assert [(log.event_type, log.new_status, log.details) for log in logs] == [
        ("created", "unsupported", "capability_not_authorized")
    ]

    # Adding the same account again is rejected with a visible error.
    _result_buttons(page, row)[0].click()
    qapp.processEvents()
    assert page.results_feedback.objectName() == "feedbackError"
    assert page.results_feedback.text() == tr("operation_error.already_in_queue")
    assert len(context.operations.list_operations()) == 1

    # The Auto Follow page shows the prepared entry as Unsupported.
    window.navigate(2)
    qapp.processEvents()
    follow = window.pages[2]
    assert follow.table.rowCount() == 1
    assert follow.table.horizontalHeaderItem(1).text() == tr("queue.col.username")
    assert [follow.table.horizontalHeaderItem(c).text() for c in range(8)] == [
        tr(key) if key else "" for key in FOLLOW_HEADER_KEYS
    ]
    assert follow.table.item(0, 1).text() == ltr_text("@alice.fb")
    assert _cell_badge_text(follow.table, 0, 5) == tr("status.unsupported")
    assert follow.table.item(0, 6).text() == tr("reason.unsupported")
    buttons = _row_buttons(follow, 0)
    # Unsupported rows: Open, Refresh status, Remove from list.
    assert [(b.objectName(), b.text()) for b in buttons] == [
        ("tableActionButton", tr("action.open_account")),
        ("tableActionButton", tr("action.refresh_status")),
        ("tableActionButton", tr("action.remove_from_queue")),
    ]
    assert all(b.toolTip() for b in buttons)

    # Dashboard counts the prepared account in the Auto Follow queue.
    window.navigate(0)
    qapp.processEvents()
    dashboard = window.pages[0]
    assert dashboard.stat_cards["total_accounts"].value_label.text() == "2"
    assert dashboard.stat_cards["follow_queue_count"].value_label.text() == "1"
    assert dashboard.stat_cards["unsupported_operations"].value_label.text() == "1"


def test_discover_add_unfollow_uses_selected_reason(window, context, qapp, monkeypatch):
    _account(context, "unfollow.one")
    _account(context, "unfollow.two")
    _account(context, "unfollow.three")
    tr = context.translator.tr
    window.navigate(1)
    qapp.processEvents()
    page = window.pages[1]

    calls: list[tuple] = []
    answers = iter(["reason.inactive_public_data", None, "سبب مخصص من المستخدم"])

    def fake_ask(parent, translator):
        calls.append((parent, translator))
        return next(answers)

    monkeypatch.setattr("app.ui.discover.ask_unfollow_reason", fake_ask)

    # First account: preset reason code is stored as-is.
    row = _row_by_username(page.results_table, 0, "unfollow.one")
    _result_buttons(page, row)[1].click()
    qapp.processEvents()
    assert len(calls) == 1 and calls[0][0] is page and calls[0][1] is context.translator
    assert page.results_feedback.objectName() == "feedbackSuccess"
    assert page.results_feedback.text() == tr(
        "discover.action.added",
        username=ltr_text("@unfollow.one"),
        queue=tr("queue.name.unfollow"),
        status=tr("status.unsupported"),
    )
    operations = context.operations.list_operations("unfollow")
    assert len(operations) == 1
    assert operations[0].operation_type == "unfollow"
    assert operations[0].status == "unsupported"
    assert operations[0].reason == "reason.inactive_public_data"

    # Second account: cancelling the dialog adds nothing.
    row = _row_by_username(page.results_table, 0, "unfollow.two")
    _result_buttons(page, row)[1].click()
    qapp.processEvents()
    assert len(calls) == 2
    assert len(context.operations.list_operations("unfollow")) == 1

    # Third account: custom reason text is preserved.
    row = _row_by_username(page.results_table, 0, "unfollow.three")
    _result_buttons(page, row)[1].click()
    qapp.processEvents()
    operations = context.operations.list_operations("unfollow")
    assert len(operations) == 2
    stored = [op for op in operations if op.username == "unfollow.three"][0]
    assert stored.reason == "سبب مخصص من المستخدم"

    # Auto Unfollow page shows the recorded reason.
    window.navigate(3)
    qapp.processEvents()
    unfollow_page = window.pages[3]
    assert unfollow_page.table.rowCount() == 2
    assert unfollow_page.table.columnCount() == 7
    row = _row_by_username(unfollow_page.table, 1, "unfollow.one")
    assert unfollow_page.table.item(row, 3).text() == tr("reason.inactive_public_data")
    assert _cell_badge_text(unfollow_page.table, row, 5) == tr("status.unsupported")
    assert unfollow_page.table.horizontalHeaderItem(3).text() == tr("queue.col.reason_added")


def test_discover_conflict_prevents_adding_to_other_queue(window, context, qapp, monkeypatch):
    _account(context, "conflict.user")
    tr = context.translator.tr
    window.navigate(1)
    qapp.processEvents()
    page = window.pages[1]
    row = _row_by_username(page.results_table, 0, "conflict.user")

    _result_buttons(page, row)[0].click()  # add to Follow queue
    qapp.processEvents()
    follow_op = context.operations.list_operations("follow")[0]

    monkeypatch.setattr(
        "app.ui.discover.ask_unfollow_reason",
        lambda parent, translator: "reason.manual_unfollow_choice",
    )
    _result_buttons(page, row)[1].click()  # try to add to Unfollow queue
    qapp.processEvents()
    assert page.results_feedback.objectName() == "feedbackError"
    assert page.results_feedback.text() == tr("operation_error.other_queue_conflict")
    assert context.operations.list_operations("unfollow") == []

    # Removing the Follow entry from its list (history kept) releases the account.
    context.operation_manager.remove_from_queue(follow_op.id)
    page.refresh()
    qapp.processEvents()
    assert not page.results_feedback.isVisible()
    row = _row_by_username(page.results_table, 0, "conflict.user")
    _result_buttons(page, row)[1].click()
    qapp.processEvents()
    assert page.results_feedback.objectName() == "feedbackSuccess"
    assert len(context.operations.list_operations("unfollow")) == 1
    assert context.operations.list_operations("follow", exclude_removed=True) == []
    assert len(context.operations.list_operations("follow")) == 1  # history keeps it


# ------------------------------------------------------------------ dialog
def test_unfollow_reason_dialog_presets_custom_reason_and_validation(qapp, context):
    tr = context.translator.tr
    dialog = UnfollowReasonDialog(context.translator)
    assert dialog.windowTitle() == tr("dialog.unfollow_reason.title")
    assert dialog.reason_combo.count() == len(PRESET_UNFOLLOW_REASONS) + 1
    assert [
        dialog.reason_combo.itemData(index) for index in range(len(PRESET_UNFOLLOW_REASONS))
    ] == list(PRESET_UNFOLLOW_REASONS)
    assert [
        dialog.reason_combo.itemText(index) for index in range(len(PRESET_UNFOLLOW_REASONS))
    ] == [tr(key) for key in PRESET_UNFOLLOW_REASONS]
    assert dialog.reason_combo.currentData() == PRESET_UNFOLLOW_REASONS[0]
    assert dialog.selected_reason() == PRESET_UNFOLLOW_REASONS[0]
    assert dialog.custom_edit.isHidden()

    dialog.show()
    qapp.processEvents()
    dialog.reason_combo.setCurrentIndex(dialog.reason_combo.findData(CUSTOM_REASON_VALUE))
    qapp.processEvents()
    assert dialog.custom_edit.isVisible()

    # Empty custom reason is rejected with a visible error.
    dialog.ok_button.click()
    qapp.processEvents()
    assert dialog.error_label.isVisible()
    assert dialog.custom_edit.property("invalid") == "true"
    assert dialog.result() != QDialog.DialogCode.Accepted

    dialog.custom_edit.setText("   ")
    dialog.ok_button.click()
    qapp.processEvents()
    assert dialog.error_label.isVisible()

    dialog.custom_edit.setText("  سبب مخصص  ")
    qapp.processEvents()
    assert not dialog.error_label.isVisible()
    assert dialog.custom_edit.property("invalid") == "false"
    dialog.ok_button.click()
    qapp.processEvents()
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert dialog.selected_reason() == "سبب مخصص"
    dialog.close()

    cancelled = UnfollowReasonDialog(context.translator)
    cancelled.show()
    qapp.processEvents()
    cancelled.cancel_button.click()
    qapp.processEvents()
    assert cancelled.result() == QDialog.DialogCode.Rejected
    cancelled.close()

    english = UnfollowReasonDialog(Translator("en"))
    assert english.reason_combo.itemText(0) == "The account is not in the suitable-accounts list"
    assert english.windowTitle() == "Add to Auto Unfollow queue"
    english.close()


# ------------------------------------------------------------ queue actions
def test_queue_search_filter_refresh_open_and_remove(window, context, qapp, monkeypatch):
    tr = context.translator.tr
    manager = context.operation_manager
    for username in ("alice.fb", "bob.store", "carol_ar"):
        manager.add_follow(_account(context, username))

    window.navigate(2)
    qapp.processEvents()
    page = window.pages[2]
    assert page.table.rowCount() == 3
    assert [_row_username(page, row) for row in range(3)] == [
        "@carol_ar",
        "@bob.store",
        "@alice.fb",
    ]

    # Search by username.
    page.search_edit.setText("bob")
    qapp.processEvents()
    assert page.table.rowCount() == 1
    assert _row_username(page, 0) == "@bob.store"
    assert not page.panel.empty_state.isVisible()

    page.search_edit.setText("no-such-user")
    qapp.processEvents()
    assert page.table.rowCount() == 0
    assert not page.table.isVisible()
    assert page.panel.empty_state.isVisible()
    assert page.panel.empty_state.title_label.text() == tr("queue.empty.filtered.title")
    assert page.panel.empty_state.text_label.text() == tr("queue.empty.filtered.text")
    assert not page.bulk_cancel_button.isEnabled() and not page.bulk_remove_button.isEnabled()

    page.search_edit.setText("")
    qapp.processEvents()
    assert page.table.rowCount() == 3

    # Filter by status.
    page.status_filter.setCurrentIndex(page.status_filter.findData("unsupported"))
    qapp.processEvents()
    assert page.table.rowCount() == 3
    page.status_filter.setCurrentIndex(page.status_filter.findData("failed"))
    qapp.processEvents()
    assert page.table.rowCount() == 0
    assert page.panel.empty_state.isVisible()
    page.status_filter.setCurrentIndex(page.status_filter.findData(""))
    qapp.processEvents()
    assert page.table.rowCount() == 3

    # Refresh status: logs a check, status stays unsupported.
    target_row = _row_by_username(page.table, 1, "carol_ar")
    operation = next(
        op for op in context.operations.list_operations("follow") if op.username == "carol_ar"
    )
    assert len(context.operations.list_operation_logs(operation.id)) == 1
    _row_buttons(page, target_row)[1].click()
    qapp.processEvents()
    assert page.action_label.isVisible()
    assert page.action_label.objectName() == "feedbackSuccess"
    assert page.action_label.text() == tr(
        "queue.feedback.refreshed", status=tr("status.unsupported")
    )
    logs = context.operations.list_operation_logs(operation.id)
    assert len(logs) == 2
    assert (logs[-1].event_type, logs[-1].details) == ("status_checked", "capability_still_unsupported")

    # Open account: launches the canonical profile URL and never changes data.
    opened: list[str] = []

    class FakeDesktop:
        @staticmethod
        def openUrl(url):
            opened.append(url.toString())
            return True

    monkeypatch.setattr("app.ui.queue_page.QDesktopServices", FakeDesktop)
    target_row = _row_by_username(page.table, 1, "carol_ar")
    _row_buttons(page, target_row)[0].click()
    qapp.processEvents()
    assert opened == ["https://www.tiktok.com/@carol_ar"]
    assert page.action_label.objectName() == "feedbackSuccess"
    assert page.action_label.text() == tr("queue.feedback.opened")
    assert context.operation_manager.get_operation(operation.id).status == "unsupported"
    assert len(context.operations.list_operation_logs(operation.id)) == 2  # opening is not logged as action

    # Remove from list: disappears from queue, stays in history.
    target_row = _row_by_username(page.table, 1, "carol_ar")
    _row_buttons(page, target_row)[2].click()
    qapp.processEvents()
    assert page.table.rowCount() == 2
    assert page.action_label.text() == tr("queue.feedback.removed")
    assert _row_username(page, 0) == "@bob.store"
    assert len(context.operations.list_operations()) == 3
    assert len(context.operations.list_operations("follow", exclude_removed=True)) == 2


def test_queue_cancel_active_rows_and_bulk_operations(window, context, qapp):
    tr = context.translator.tr
    manager = context.operation_manager
    a1 = _account(context, "user.one")
    a2 = _account(context, "user.two")
    a3 = _account(context, "user.three")
    a4 = _account(context, "user.four")

    # Prepared entries while no official capability is authorized.
    op1 = manager.add_follow(a1)
    op2 = manager.add_follow(a2)
    assert op1.status == op2.status == "unsupported"

    _authorize(context, "follow")
    op3 = manager.add_follow(a3)
    op4 = manager.add_follow(a4)
    assert op3.status == op4.status == "awaiting_authorized_provider"

    window.navigate(2)
    qapp.processEvents()
    page = window.pages[2]
    assert page.table.rowCount() == 4
    # Newest first: a4 (active), a3 (active), a2 (unsupported), a1 (unsupported).
    assert [_row_username(page, row) for row in range(4)] == [
        "@user.four",
        "@user.three",
        "@user.two",
        "@user.one",
    ]

    active_buttons = _row_buttons(page, 0)
    assert [(b.objectName(), b.text()) for b in active_buttons] == [
        ("tableActionButton", tr("action.open_account")),
        ("tableDangerAction", tr("action.cancel_request")),
        ("tableActionButton", tr("action.refresh_status")),
    ]

    # Cancel the first active request.
    active_buttons[1].click()
    qapp.processEvents()
    assert page.action_label.objectName() == "feedbackSuccess"
    assert page.action_label.text() == tr("queue.feedback.cancelled")
    cancelled_op = manager.get_operation(op4.id)
    assert cancelled_op.status == "cancelled" and cancelled_op.completed_at is None
    logs = context.operations.list_operation_logs(op4.id)
    assert [(log.event_type, log.previous_status, log.new_status, log.details) for log in logs][-1] == (
        "transition",
        "awaiting_authorized_provider",
        "cancelled",
        "cancelled_by_user",
    )
    assert page.table.rowCount() == 4  # cancelled entry remains listed until removed
    row0_buttons = _row_buttons(page, 0)
    assert [b.objectName() for b in row0_buttons] == ["tableActionButton", "tableActionButton"]
    assert _cell_badge_text(page.table, 0, 5) == tr("status.cancelled")

    # Select the two unsupported rows and remove them in bulk.
    unsupported_two_row = _row_by_username(page.table, 1, "user.two")
    unsupported_one_row = _row_by_username(page.table, 1, "user.one")
    checkbox_two = page._row_checkbox(unsupported_two_row)
    checkbox_one = page._row_checkbox(unsupported_one_row)
    assert isinstance(checkbox_two, QCheckBox) and isinstance(checkbox_one, QCheckBox)
    checkbox_two.setChecked(True)
    checkbox_one.setChecked(True)
    qapp.processEvents()
    assert page._selected_ids == {op1.id, op2.id}
    assert not page.bulk_cancel_button.isEnabled()  # unsupported entries are not active
    assert page.bulk_remove_button.isEnabled()
    page.bulk_remove_button.click()
    qapp.processEvents()
    assert page.action_label.objectName() == "feedbackSuccess"
    assert page.action_label.text() == tr("queue.feedback.bulk_done", done=2)
    assert page.table.rowCount() == 2
    assert _row_username(page, 0) == "@user.four"
    assert _row_username(page, 1) == "@user.three"
    assert len(context.operations.list_operations()) == 4  # history untouched
    assert len(context.operations.list_operations("follow", exclude_removed=True)) == 2
    assert page._selected_ids == set()
    assert not page.bulk_remove_button.isEnabled() and not page.bulk_cancel_button.isEnabled()

    # Select all → the remaining active request (user.three) can be cancelled in bulk.
    page.select_all_check.setChecked(True)
    qapp.processEvents()
    assert page._selected_ids == {op3.id, op4.id}
    assert page.bulk_cancel_button.isEnabled()  # user.three is still active
    assert page.bulk_remove_button.isEnabled()  # user.four is cancelled
    page.bulk_cancel_button.click()
    qapp.processEvents()
    assert page.action_label.text() == tr("queue.feedback.bulk_done", done=1)
    assert manager.get_operation(op3.id).status == "cancelled"
    assert page.table.rowCount() == 2
    assert not page.select_all_check.isChecked()
    assert page._selected_ids == set()
    assert all(
        _cell_badge_text(page.table, row, 5) == tr("status.cancelled") for row in range(2)
    )


def test_queue_pause_resume_and_english_retranslation(window, context, qapp):
    tr = context.translator.tr
    window.navigate(2)
    qapp.processEvents()
    page = window.pages[2]
    assert page.pause_button.text() == tr("queue.pause")
    assert page.paused_badge.isHidden() and page.paused_hint.isHidden()

    page.pause_button.click()
    qapp.processEvents()
    assert context.settings.get(SettingKey.FOLLOW_QUEUE_PAUSED.value) == "true"
    assert context.operation_manager.is_queue_paused("follow") is True
    assert page.pause_button.text() == tr("queue.resume")
    assert page.paused_badge.isVisible() and page.paused_badge.text() == tr("queue.paused_badge")
    assert page.paused_hint.isVisible() and page.paused_hint.text() == tr("queue.paused_hint")
    assert page.action_label.text() == tr("queue.feedback.paused")

    # The other queue is unaffected.
    window.navigate(3)
    qapp.processEvents()
    unfollow_page = window.pages[3]
    assert unfollow_page.pause_button.text() == tr("queue.pause")
    assert context.operation_manager.is_queue_paused("unfollow") is False

    # English retranslation keeps the paused state.
    window.lang_button.click()
    qapp.processEvents()
    assert window.pages[2].pause_button.text() == "Resume queue"
    assert window.pages[2].paused_badge.text() == "Paused"
    assert window.pages[2].paused_hint.text() == (
        "The queue is paused; new requests will not be processed until resumed."
    )
    assert window.pages[3].pause_button.text() == "Pause queue"
    assert window.pages[2].queue_title.text() == "Auto Follow queue accounts"
    assert window.pages[2].search_edit.placeholderText() == "Search by username..."
    assert window.pages[2].filter_label.text() == "Status:"
    assert window.pages[2].status_filter.itemText(0) == "All statuses"
    assert window.pages[2].status_filter.itemText(1) == "Queued"
    assert window.pages[2].status_filter.itemText(7) == "Unsupported"
    assert window.pages[2].select_all_check.text() == "Select all"
    assert window.pages[2].bulk_cancel_button.text() == "Cancel selected"
    assert window.pages[2].bulk_remove_button.text() == "Remove selected"
    assert window.pages[2].table.horizontalHeaderItem(1).text() == "Username"
    assert window.pages[2].table.horizontalHeaderItem(5).text() == "Operation status"
    assert window.pages[2].note_label.text().startswith("Rows shown here are actual operations")

    # Resume from the re-translated button.
    window.navigate(2)
    qapp.processEvents()
    follow_page = window.pages[2]
    follow_page.pause_button.click()
    qapp.processEvents()
    assert context.settings.get(SettingKey.FOLLOW_QUEUE_PAUSED.value) == "false"
    assert follow_page.pause_button.text() == "Pause queue"
    assert follow_page.paused_badge.isHidden() and follow_page.paused_hint.isHidden()
    assert follow_page.action_label.text() == "The queue was resumed."


def test_queue_retry_failed_operation_from_ui(window, context, qapp):
    tr = context.translator.tr
    _authorize(context, "follow")
    manager = context.operation_manager
    rejected = lambda op_context: ExecutionOutcome(confirmed=False, error_message="provider_rejected")  # noqa: E731
    manager._executor_resolver = lambda op_type: rejected
    account_id = _account(context, "retry.ui")
    failed = manager.add_follow(account_id, reason="reason.added_from_discovery")
    assert failed.status == "failed"
    manager._executor_resolver = None  # back to "no executor registered"

    window.navigate(2)
    qapp.processEvents()
    page = window.pages[2]
    assert page.table.rowCount() == 1
    assert _cell_badge_text(page.table, 0, 5) == tr("status.failed")
    assert page.table.item(0, 6).text() == tr("message.provider_rejected")
    buttons = _row_buttons(page, 0)
    assert [(b.objectName(), b.text()) for b in buttons] == [
        ("tableActionButton", tr("action.open_account")),
        ("tableWarningAction", tr("action.retry")),
        ("tableActionButton", tr("action.remove_from_queue")),
    ]

    buttons[1].click()
    qapp.processEvents()
    assert page.action_label.objectName() == "feedbackSuccess"
    assert page.action_label.text() == tr(
        "queue.feedback.retried", status=tr("status.awaiting_authorized_provider")
    )
    assert page.table.rowCount() == 1
    assert _cell_badge_text(page.table, 0, 5) == tr("status_short.awaiting_authorized_provider")
    history = context.operations.list_operations()
    assert len(history) == 2
    newest, oldest = history
    assert oldest.id == failed.id and oldest.queue_removed is True and oldest.status == "failed"
    assert newest.id != failed.id and newest.status == "awaiting_authorized_provider"
    assert newest.queue_removed is False
    old_logs = context.operations.list_operation_logs(failed.id)
    assert (old_logs[-1].event_type, old_logs[-1].details) == (
        "removed_from_queue",
        "replaced_by_retry",
    )
    new_logs = context.operations.list_operation_logs(newest.id)
    assert (new_logs[0].event_type, new_logs[0].details) == (
        "created",
        f"retry_of:{failed.id}",
    )


# ------------------------------------------------------------- history logs
def test_history_logs_panel_shows_transitions_and_retranslates(window, context, qapp):
    tr = context.translator.tr
    manager = context.operation_manager

    first_account = _account(context, "hist.one")
    op_one = manager.add_follow(first_account)
    manager.refresh_operation_status(op_one.id)
    manager.remove_from_queue(op_one.id)  # removed from queue, kept in history

    _authorize(context, "follow")
    rejected = lambda op_context: ExecutionOutcome(confirmed=False, error_message="provider_rejected")  # noqa: E731
    manager._executor_resolver = lambda op_type: rejected
    failed = manager.add_follow(_account(context, "hist.two"))
    manager._executor_resolver = None

    # Queue views: only the failed entry is still visible in Auto Follow.
    visible_queue = context.operations.list_operations("follow", exclude_removed=True)
    assert [row.id for row in visible_queue] == [failed.id]
    assert len(context.operations.list_operations("follow")) == 2

    window.navigate(4)
    qapp.processEvents()
    history = window.pages[4]
    table = history.table
    assert table.rowCount() == 2
    assert table.columnCount() == 8
    assert [table.item(row, 1).text() for row in range(2)] == [
        ltr_text("@hist.two"),
        ltr_text("@hist.one"),
    ]
    # Error cell is localised from the stored code; tooltip keeps the raw code.
    assert table.item(0, 7).text() == tr("message.provider_rejected")
    assert table.item(0, 7).toolTip() == "provider_rejected"
    assert table.item(1, 7).text() == tr("common.none")

    # Row 0 (failed operation) auto-selected → its transition log is shown.
    assert table.currentRow() == 0
    logs_table = history.logs_table
    assert logs_table.isVisible()
    assert not history.logs_hint.isVisible()
    assert logs_table.columnCount() == 5
    assert [logs_table.horizontalHeaderItem(col).text() for col in range(5)] == [
        tr("history.logs.col.time"),
        tr("history.logs.col.event"),
        tr("history.logs.col.previous"),
        tr("history.logs.col.new"),
        tr("history.logs.col.details"),
    ]
    assert logs_table.rowCount() == 3
    assert [logs_table.item(row, 1).text() for row in range(3)] == [
        tr("log.event.created"),
        tr("log.event.transition"),
        tr("log.event.transition"),
    ]
    assert logs_table.item(0, 2).text() == "—"
    assert logs_table.item(0, 3).text() == tr("status_short.queued")
    assert logs_table.item(0, 4).text() == tr("log.detail.capability_authorized")
    assert logs_table.item(1, 3).text() == tr("status.processing")
    assert logs_table.item(1, 4).text() == tr("log.detail.execution_started")
    assert logs_table.item(2, 3).text() == tr("status.failed")
    assert logs_table.item(2, 4).text() == tr("log.detail.execution_failed")

    # Selecting the removed operation shows its own log (including removal).
    history.table.setCurrentCell(1, 0)
    qapp.processEvents()
    assert logs_table.rowCount() == 3
    assert [logs_table.item(row, 1).text() for row in range(3)] == [
        tr("log.event.created"),
        tr("log.event.status_checked"),
        tr("log.event.removed_from_queue"),
    ]
    assert logs_table.item(1, 4).text() == tr("log.detail.capability_still_unsupported")
    assert logs_table.item(2, 2).text() == tr("status.unsupported")
    assert logs_table.item(2, 3).text() == tr("status.unsupported")
    assert logs_table.item(2, 4).text() == tr("log.detail.removed_by_user")

    # English retranslation of table + log panel.
    window.lang_button.click()
    qapp.processEvents()
    assert window.page_title.text() == "Operation History"
    assert history.table.horizontalHeaderItem(7).text() == "Error details"
    assert history.logs_title.text() == "Operation transition log"
    assert [history.logs_table.horizontalHeaderItem(col).text() for col in range(5)] == [
        "Time",
        "Event",
        "Previous status",
        "New status",
        "Details",
    ]
    assert history.table.item(0, 7).text() == "The provider rejected the operation."
    assert history.logs_table.rowCount() == 3
    assert history.logs_table.item(0, 1).text() == "Operation created"
    assert history.logs_table.item(0, 3).text() == "Queued"
    assert history.logs_table.item(0, 4).text() == "Capability is authorized"
    assert history.logs_table.item(2, 4).text() == "Execution failed"
    assert history.logs_table.item(2, 3).text() == "Failed"


def test_history_empty_state_and_hint(window, context, qapp):
    tr = context.translator.tr
    window.navigate(4)
    qapp.processEvents()
    history = window.pages[4]
    assert history.panel.empty_state.isVisible()
    assert not history.panel.table.isVisible()
    assert history.logs_table.isHidden()
    assert history.logs_hint.isVisible()
    assert history.logs_hint.text() == tr("history.logs.hint")
