"""UI tests for Phase 5 delivery: backup/restore card, export card, dialogs."""

from __future__ import annotations

import json

from PySide6.QtWidgets import QDialog

from app.database.models import DiscoveredAccount
from app.services.export_service import ExportError
from app.ui.dialogs import ConfirmDialog


def _account(context, username: str) -> int:
    with context.database.session() as session:
        account = DiscoveredAccount(
            username=username,
            display_name=username.split(".")[0].title(),
            profile_url=f"https://www.tiktok.com/@{username}",
            discovery_keyword="Follow Back",
            relevance_score=80.0,
            classification="high",
        )
        session.add(account)
        session.flush()
        return account.id


def _open_settings(window, qapp):
    window.navigate(5)
    qapp.processEvents()
    return window.pages[5]


def _select_backup(page, qapp, name: str) -> int:
    for index, backup in enumerate(page._backups):
        if backup.name == name:
            page.backups_table.setCurrentCell(index, 0)
            qapp.processEvents()
            return index
    raise AssertionError(f"backup {name} is not listed")


# ------------------------------------------------------------ initial state
def test_backup_and_export_cards_initial_state_and_retranslation(window, context, qapp):
    tr = context.translator.tr
    page = _open_settings(window, qapp)

    # Backup card
    assert page.backup_title.text() == tr("settings.backup.title")
    assert page.backup_subtitle.text() == tr("settings.backup.subtitle")
    assert page.backup_create_button.text() == tr("settings.backup.create")
    assert page.backup_restore_button.text() == tr("settings.backup.restore")
    assert page.backup_delete_button.text() == tr("settings.backup.delete")
    assert page.backup_note.text() == tr("settings.backup.note")
    assert page.backups_table.rowCount() == 0
    assert page.backups_table.isHidden()
    assert page.backup_empty.isVisible()
    assert page.backup_empty.text() == tr("settings.backup.empty")
    assert not page.backup_restore_button.isEnabled()
    assert not page.backup_delete_button.isEnabled()
    assert page.backup_location_label.text() == tr(
        "settings.backup.location", path=str(context.paths.backup_dir), count=0
    )
    assert page.backup_message.isHidden()

    # Export card
    assert page.export_title.text() == tr("settings.export.title")
    assert page.export_subtitle.text() == tr("settings.export.subtitle")
    assert page.export_format_label.text() == tr("settings.export.format")
    assert [page.export_format_combo.itemData(i) for i in range(page.export_format_combo.count())] == [
        "csv",
        "json",
    ]
    assert page.export_format_combo.currentData() == "csv"
    assert page.export_accounts_button.text() == tr("settings.export.accounts")
    assert page.export_operations_button.text() == tr("settings.export.operations")
    assert page.export_all_button.text() == tr("settings.export.all")
    assert page.open_exports_button.text() == tr("settings.export.open_folder")
    assert page.export_location_label.text() == tr(
        "settings.export.location", path=str(context.paths.exports_dir)
    )
    assert page.export_note.text() == tr("settings.export.note")
    assert page.export_message.isHidden()
    assert page.db_note.text() == tr("settings.database.backup_note")

    # English retranslation.
    window.lang_button.click()
    qapp.processEvents()
    assert page.backup_title.text() == "Backup & restore"
    assert page.backup_create_button.text() == "Create backup"
    assert page.backup_empty.text() == "No backups yet. Press “Create backup” to start."
    assert page.backup_restore_button.text() == "Restore selected"
    assert page.export_title.text() == "Export data"
    assert page.export_accounts_button.text() == "Export accounts"
    assert page.export_operations_button.text() == "Export operations"
    assert page.export_all_button.text() == "Export all (JSON)"
    assert page.export_format_label.text() == "Format"
    assert page.export_note.text().startswith("CSV is Excel-friendly")


# ------------------------------------------------------------ backup flow
def test_backup_create_restore_delete_via_ui(window, context, qapp, monkeypatch):
    tr = context.translator.tr
    _account(context, "keep.user")
    page = _open_settings(window, qapp)

    # Create backup.
    page.backup_create_button.click()
    qapp.processEvents()
    assert page.backups_table.rowCount() == 1
    assert page.backups_table.isVisible() and page.backup_empty.isHidden()
    backup = page._backups[0]
    assert backup.path.exists()
    assert page.backup_message.isVisible()
    assert page.backup_message.objectName() == "feedbackSuccess"
    assert page.backup_message.text() == tr("settings.backup.created", name=backup.name)
    assert page.backup_location_label.text() == tr(
        "settings.backup.location", path=str(context.paths.backup_dir), count=1
    )
    assert not page.backup_restore_button.isEnabled() and not page.backup_delete_button.isEnabled()

    # Selecting a row enables the backup-specific actions.
    page.backups_table.setCurrentCell(0, 0)
    qapp.processEvents()
    assert page.backup_restore_button.isEnabled() and page.backup_delete_button.isEnabled()

    # Add another account after the backup; dashboard shows 2.
    _account(context, "extra.user")
    window.navigate(0)
    qapp.processEvents()
    assert window.pages[0].stat_cards["total_accounts"].value_label.text() == "2"
    window.navigate(5)
    qapp.processEvents()
    page = window.pages[5]

    confirm_calls: list[dict] = []

    def fake_confirm(parent, translator, **kwargs):
        confirm_calls.append(kwargs)
        return fake_confirm.result

    fake_confirm.result = False
    monkeypatch.setattr("app.ui.settings.ask_confirmation", fake_confirm)

    # Cancelled confirmation → nothing happens.
    _select_backup(page, qapp, backup.name)
    page.backup_restore_button.click()
    qapp.processEvents()
    assert len(confirm_calls) == 1
    assert confirm_calls[0]["title"] == tr("dialog.confirm_restore.title")
    assert backup.name in confirm_calls[0]["message"]
    assert confirm_calls[0]["confirm_label"] == tr("dialog.confirm_restore.confirm")
    assert confirm_calls[0]["danger"] is True
    assert context.accounts.list_discovered().total == 2
    assert page.backups_table.rowCount() == 1

    # Confirmed restore → database replaced, safety backup created, pages refreshed.
    fake_confirm.result = True
    _select_backup(page, qapp, backup.name)
    page.backup_restore_button.click()
    qapp.processEvents()

    assert len(confirm_calls) == 2
    assert context.accounts.list_discovered().total == 1
    assert [item.username for item in context.accounts.list_discovered().items] == ["keep.user"]
    backup_names = [item.name for item in page._backups]
    assert len(backup_names) == 2 and backup.name in backup_names
    safety = [name for name in backup_names if name.startswith("pre_restore_")]
    assert len(safety) == 1
    assert page.backup_message.objectName() == "feedbackSuccess"
    assert page.backup_message.text() == tr(
        "settings.backup.restored", name=backup.name, safety=safety[0]
    )
    assert page.backups_table.rowCount() == 2
    assert not page.backup_restore_button.isEnabled()  # selection reset after refresh
    # The dashboard (another page) was refreshed automatically after restore.
    assert window.pages[0].stat_cards["total_accounts"].value_label.text() == "1"

    # Delete cancelled → safety backup remains.
    _select_backup(page, qapp, safety[0])
    fake_confirm.result = False
    page.backup_delete_button.click()
    qapp.processEvents()
    assert len(confirm_calls) == 3
    assert confirm_calls[-1]["title"] == tr("dialog.confirm_delete.title")
    assert safety[0] in confirm_calls[-1]["message"]
    assert [item.name for item in page._backups] == backup_names

    # Delete confirmed → file removed, list updated.
    fake_confirm.result = True
    page.backup_delete_button.click()
    qapp.processEvents()
    assert [item.name for item in page._backups] == [backup.name]
    assert page.backup_message.objectName() == "feedbackSuccess"
    assert page.backup_message.text() == tr("settings.backup.deleted", name=safety[0])
    assert not (context.paths.backup_dir / safety[0]).exists()
    assert page.backups_table.rowCount() == 1


def test_corrupt_backup_in_ui_reports_error_and_keeps_data(window, context, qapp, monkeypatch):
    tr = context.translator.tr
    _account(context, "safe.user")
    (context.paths.backup_dir / "corrupt.db").write_bytes(b"this is not sqlite")
    page = _open_settings(window, qapp)

    assert page.backups_table.rowCount() == 1
    _select_backup(page, qapp, "corrupt.db")
    monkeypatch.setattr("app.ui.settings.ask_confirmation", lambda *args, **kwargs: True)
    page.backup_restore_button.click()
    qapp.processEvents()

    assert page.backup_message.objectName() == "feedbackError"
    assert page.backup_message.text() == tr("backup_error.invalid_backup")
    assert context.accounts.list_discovered().total == 1
    assert (context.paths.backup_dir / "corrupt.db").exists()
    assert [item.username for item in context.accounts.list_discovered().items] == ["safe.user"]


# ------------------------------------------------------------ export flow
def test_export_actions_via_ui(window, context, qapp, monkeypatch):
    tr = context.translator.tr
    alice_id = _account(context, "alice.fb")
    _account(context, "bob.store")
    context.operation_manager.add_follow(alice_id, reason="reason.added_from_discovery")

    page = _open_settings(window, qapp)
    exports_dir = context.paths.exports_dir

    # Accounts CSV (default format).
    page.export_accounts_button.click()
    qapp.processEvents()
    account_csv = sorted(exports_dir.glob("accounts_*.csv"))
    assert len(account_csv) == 1
    assert account_csv[0].read_bytes().startswith(b"\xef\xbb\xbf")
    assert page.export_message.isVisible()
    assert page.export_message.objectName() == "feedbackSuccess"
    assert page.export_message.text() == tr(
        "settings.export.done",
        kind=tr("settings.export.kind.accounts"),
        count=2,
        path=str(account_csv[0]),
    )

    # Accounts JSON.
    page.export_format_combo.setCurrentIndex(page.export_format_combo.findData("json"))
    qapp.processEvents()
    page.export_accounts_button.click()
    qapp.processEvents()
    account_json = sorted(exports_dir.glob("accounts_*.json"))
    assert len(account_json) == 1
    payload = json.loads(account_json[0].read_text(encoding="utf-8"))
    assert [row["username"] for row in payload["accounts"]] == ["alice.fb", "bob.store"]
    assert page.export_message.text() == tr(
        "settings.export.done",
        kind=tr("settings.export.kind.accounts"),
        count=2,
        path=str(account_json[0]),
    )

    # Operations JSON.
    page.export_operations_button.click()
    qapp.processEvents()
    operation_json = sorted(exports_dir.glob("operations_*.json"))
    assert len(operation_json) == 1
    payload = json.loads(operation_json[0].read_text(encoding="utf-8"))
    assert len(payload["operations"]) == 1
    assert payload["operations"][0]["username"] == "alice.fb"
    assert payload["operations"][0]["in_queue"] is True
    assert page.export_message.text() == tr(
        "settings.export.done",
        kind=tr("settings.export.kind.operations"),
        count=1,
        path=str(operation_json[0]),
    )

    # Operations CSV.
    page.export_format_combo.setCurrentIndex(page.export_format_combo.findData("csv"))
    qapp.processEvents()
    page.export_operations_button.click()
    qapp.processEvents()
    operation_csv = sorted(exports_dir.glob("operations_*.csv"))
    assert len(operation_csv) == 1
    assert "username" in operation_csv[0].read_text(encoding="utf-8-sig").splitlines()[0]
    assert page.export_message.text() == tr(
        "settings.export.done",
        kind=tr("settings.export.kind.operations"),
        count=1,
        path=str(operation_csv[0]),
    )

    # Export everything as JSON (ignores the format combo).
    page.export_all_button.click()
    qapp.processEvents()
    all_files = sorted(exports_dir.glob("tikfollow_all_*.json"))
    assert len(all_files) == 1
    all_payload = json.loads(all_files[0].read_text(encoding="utf-8"))
    expected_total = (
        len(all_payload["accounts"])
        + len(all_payload["operations"])
        + len(all_payload["keywords"])
        + len(all_payload["operation_logs"])
    )
    assert page.export_message.objectName() == "feedbackSuccess"
    assert page.export_message.text() == tr(
        "settings.export.done",
        kind=tr("settings.export.kind.all"),
        count=expected_total,
        path=str(all_files[0]),
    )

    # Export failure is shown as a localised error.
    def failing_export(fmt="csv"):
        raise ExportError("export_failed")

    monkeypatch.setattr(context.exports, "export_accounts", failing_export)
    page.export_accounts_button.click()
    qapp.processEvents()
    assert page.export_message.objectName() == "feedbackError"
    assert page.export_message.text() == tr("export_error.export_failed")

    # Open export folder button launches the folder in the system file browser.
    opened: list[str] = []

    class FakeDesktop:
        @staticmethod
        def openUrl(url):
            opened.append(url.toLocalFile())
            return True

    monkeypatch.setattr("app.ui.settings.QDesktopServices", FakeDesktop)
    page.open_exports_button.click()
    qapp.processEvents()
    assert len(opened) == 1
    from pathlib import Path

    assert Path(opened[0]) == exports_dir


def test_export_messages_are_cleared_on_language_switch(window, context, qapp):
    page = _open_settings(window, qapp)
    page.export_accounts_button.click()
    qapp.processEvents()
    assert page.export_message.isVisible()
    window.lang_button.click()
    qapp.processEvents()
    assert page.export_message.isHidden()
    assert page.export_title.text() == "Export data"
    assert page.backup_title.text() == "Backup & restore"


# ------------------------------------------------------------------ dialog
def test_confirm_dialog_buttons_object_names_and_results(qapp, context):
    tr = context.translator.tr
    dialog = ConfirmDialog(
        context.translator,
        title="Restore?",
        message="Body text",
        confirm_label="Go",
        danger=True,
    )
    assert dialog.windowTitle() == "Restore?"
    assert dialog.title_label.text() == "Restore?"
    assert dialog.message_label.text() == "Body text"
    assert dialog.confirm_button.text() == "Go"
    assert dialog.confirm_button.objectName() == "dangerButton"
    assert dialog.cancel_button.text() == tr("dialog.common.cancel")
    assert dialog.cancel_button.objectName() == "secondaryButton"
    dialog.show()
    qapp.processEvents()
    dialog.cancel_button.click()
    qapp.processEvents()
    assert dialog.result() == QDialog.DialogCode.Rejected
    dialog.close()

    dialog2 = ConfirmDialog(
        context.translator,
        title="Safe?",
        message="Body",
        confirm_label="OK",
        danger=False,
    )
    assert dialog2.confirm_button.objectName() == "primaryButton"
    dialog2.show()
    qapp.processEvents()
    dialog2.confirm_button.click()
    qapp.processEvents()
    assert dialog2.result() == QDialog.DialogCode.Accepted
    dialog2.close()
