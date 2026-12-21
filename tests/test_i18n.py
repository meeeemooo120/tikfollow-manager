"""Translation catalogue and language controller tests."""

from __future__ import annotations

import string
from pathlib import Path

import pytest
from PySide6.QtCore import Qt

from app.constants import (
    AUTHORIZATION_STATUSES,
    CAPABILITY_NAMES,
    OPERATION_STATUSES,
    OPERATION_TYPES,
    RELEVANCE_CLASSES,
    SUPPORTED_LANGUAGES,
    TARGET_ACCOUNT_TYPE_OPTIONS,
    AdapterSkipReason,
)
from app.core.i18n import TRANSLATIONS, Translator
from app.providers import BUILTIN_PROVIDER_NAMES
from app.ui.auto_follow import AutoFollowPage
from app.ui.auto_unfollow import AutoUnfollowPage
from app.ui.dashboard import _STAT_SPECS, DashboardPage
from app.ui.discover import _SEARCH_FIELDS, DiscoverPage
from app.ui.operation_history import OperationHistoryPage
from app.ui.settings import SettingsPage


def _placeholders(text: str) -> set[str]:
    return {field for _, field, _, _ in string.Formatter().parse(text) if field is not None}


def test_translation_keys_match_between_arabic_and_english():
    arabic, english = TRANSLATIONS["ar"], TRANSLATIONS["en"]
    assert set(arabic) == set(english)
    assert all(isinstance(value, str) and value.strip() for value in arabic.values())
    assert all(isinstance(value, str) and value.strip() for value in english.values())


def test_format_placeholders_match_between_languages():
    for key, arabic_text in TRANSLATIONS["ar"].items():
        assert _placeholders(arabic_text) == _placeholders(TRANSLATIONS["en"][key]), key


def test_ui_vocabulary_is_fully_translated():
    keys: set[str] = set()
    for page_cls in (DashboardPage, DiscoverPage, AutoFollowPage, AutoUnfollowPage, OperationHistoryPage, SettingsPage):
        keys.add(page_cls.TITLE_KEY)
        keys.add(page_cls.SUBTITLE_KEY)

    for spec_key, _icon, _accent in _STAT_SPECS:
        keys.add(f"stat.{spec_key}.title")
        keys.add(f"stat.{spec_key}.hint")

    for key, _row, _column in _SEARCH_FIELDS:
        keys.add(f"discover.search.{key}")

    for capability in CAPABILITY_NAMES:
        keys.add(f"capability.{capability}")
    for status in OPERATION_STATUSES:
        keys.add(f"status.{status}")
        keys.add(f"status_short.{status}")
    for operation_type in OPERATION_TYPES:
        keys.add(f"operation.{operation_type}")
    for auth_status in AUTHORIZATION_STATUSES:
        keys.add(f"auth.{auth_status}")
    for account_type in TARGET_ACCOUNT_TYPE_OPTIONS:
        keys.add(f"option.account_type.{account_type}")
    for code in SUPPORTED_LANGUAGES:
        keys.add(f"option.language.{code}")
    for prefix in ("follow", "unfollow"):
        for suffix in ("title.unsupported", "text.unsupported", "title.supported", "text.supported"):
            keys.add(f"{prefix}.banner.{suffix}")

    for classification in RELEVANCE_CLASSES:
        keys.add(f"classification.{classification}")
    keys.add("source.unknown")
    for source_name in BUILTIN_PROVIDER_NAMES:
        keys.add(f"source.{source_name}")
    for source_type in ("official_api", "local_file"):
        keys.add(f"source_type.{source_type}")
    for reason in AdapterSkipReason:
        keys.add(f"source.skip.{reason.value}")
    for code in (
        "file_not_selected",
        "file_not_found",
        "unsupported_format",
        "missing_username_column",
        "invalid_json",
        "invalid_rows",
        "read_error",
        "empty_keyword",
        "unexpected",
        "unsupported",
    ):
        keys.add(f"provider_error.{code}")

    for code in (
        "account_not_found",
        "operation_not_found",
        "already_in_queue",
        "other_queue_conflict",
        "already_succeeded",
        "not_cancellable",
        "not_retryable",
        "not_refreshable",
        "active_operation",
        "reason_required",
        "invalid_operation_type",
        "unexpected",
    ):
        keys.add(f"operation_error.{code}")
    for reason in (
        "added_from_discovery",
        "not_in_suitable_list",
        "inactive_public_data",
        "duplicate_or_invalid",
        "manual_unfollow_choice",
        "other",
    ):
        keys.add(f"reason.{reason}")
    for status in OPERATION_STATUSES:
        keys.add(f"reason.{status}")
    for message in (
        "confirmed_by_authorized_provider",
        "unconfirmed_result",
        "executor_exception",
        "provider_rejected",
        "rate_limited",
        "auth_expired",
    ):
        keys.add(f"message.{message}")
    for event in ("created", "transition", "status_checked", "removed_from_queue"):
        keys.add(f"log.event.{event}")
    for state in ("not_configured", "not_connected", "connected", "expired"):
        keys.add(f"connector.state.{state}")
    for code in (
        "not_configured",
        "not_connected",
        "invalid_client_key",
        "invalid_client_secret",
        "invalid_redirect_uri",
        "invalid_scopes",
        "credential_store_error",
        "oauth_flow_not_started",
        "oauth_state_mismatch",
        "oauth_code_missing",
        "oauth_denied",
        "oauth_error",
        "token_exchange_failed",
        "token_refresh_failed",
        "authentication_expired",
        "insufficient_scope",
        "rate_limited",
        "network_error",
        "api_error",
        "revoke_failed",
        "session_invalid",
        "unexpected",
        "login_timeout",
        "login_cancelled",
        "listen_failed",
    ):
        keys.add(f"connector_error.{code}")
    for detail in (
        "capability_not_authorized",
        "capability_authorized",
        "capability_unavailable",
        "capability_still_unsupported",
        "capability_now_supported",
        "no_executor_available",
        "execution_started",
        "execution_confirmed",
        "execution_failed",
        "cancelled_by_user",
        "removed_by_user",
        "replaced_by_retry",
    ):
        keys.add(f"log.detail.{detail}")

    for key in (
        "settings.backup.title",
        "settings.backup.subtitle",
        "settings.backup.create",
        "settings.backup.restore",
        "settings.backup.delete",
        "settings.backup.col.name",
        "settings.backup.col.date",
        "settings.backup.col.size",
        "settings.backup.empty",
        "settings.backup.location",
        "settings.backup.size_kb",
        "settings.backup.note",
        "settings.backup.created",
        "settings.backup.restored",
        "settings.backup.deleted",
        "settings.export.title",
        "settings.export.subtitle",
        "settings.export.format",
        "settings.export.accounts",
        "settings.export.operations",
        "settings.export.all",
        "settings.export.open_folder",
        "settings.export.location",
        "settings.export.done",
        "settings.export.kind.accounts",
        "settings.export.kind.operations",
        "settings.export.kind.all",
        "settings.export.note",
        "settings.database.backup_note",
        "dialog.confirm_restore.title",
        "dialog.confirm_restore.message",
        "dialog.confirm_restore.confirm",
        "dialog.confirm_delete.title",
        "dialog.confirm_delete.message",
        "dialog.confirm_delete.confirm",
    ):
        keys.add(key)
    for code in (
        "not_supported",
        "database_missing",
        "backup_not_found",
        "invalid_backup_name",
        "invalid_backup",
        "integrity_failed",
        "restore_failed",
        "backup_failed",
    ):
        keys.add(f"backup_error.{code}")
    for code in ("unsupported_format", "export_failed"):
        keys.add(f"export_error.{code}")

    missing = [key for key in sorted(keys) if key not in TRANSLATIONS["ar"] or key not in TRANSLATIONS["en"]]
    assert missing == []


def test_translator_language_switching_signals_and_direction():
    translator = Translator("ar")
    events: list[str] = []
    translator.language_changed.connect(events.append)

    assert translator.language == "ar"
    assert translator.is_rtl is True
    assert translator.layout_direction == Qt.LayoutDirection.RightToLeft
    assert translator.tr("nav.dashboard") == "لوحة التحكم"

    translator.set_language("en")
    assert translator.language == "en"
    assert translator.is_rtl is False
    assert translator.layout_direction == Qt.LayoutDirection.LeftToRight
    assert translator.tr("nav.dashboard") == "Dashboard"
    assert events == ["en"]

    translator.set_language("en")  # no-op, no duplicate signal
    assert events == ["en"]

    with pytest.raises(ValueError):
        translator.set_language("fr")

    translator.set_language("ar")
    assert events == ["en", "ar"]
    assert translator.layout_direction == Qt.LayoutDirection.RightToLeft


def test_translator_formats_arguments_and_handles_missing_keys():
    translator = Translator("en")
    assert translator.tr("sidebar.version", version="9.9.9") == "Version 9.9.9"
    assert translator.tr("dashboard.keywords.summary", active=2, total=15) == "Enabled search keywords: 2 of 15"
    assert translator.tr("unknown.key.for.test") == "unknown.key.for.test"
    # Missing format kwargs must never crash the UI.
    assert translator.tr("sidebar.version") == "Version {version}"


def test_translator_falls_back_to_english(monkeypatch):
    translator = Translator("ar")
    monkeypatch.setitem(TRANSLATIONS["en"], "temporary.only_english", "Fallback text")
    assert translator.tr("temporary.only_english") == "Fallback text"


def test_translation_catalog_has_no_duplicate_literal_keys():
    import ast

    source = (Path(__file__).resolve().parents[1] / "app" / "core" / "i18n.py").read_text(
        encoding="utf-8"
    )
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, ast.Dict):
            keys = [
                key.value
                for key in node.keys
                if isinstance(key, ast.Constant) and isinstance(key.value, str)
            ]
            if len(keys) > 50:  # the two language dictionaries
                duplicates = {key for key in keys if keys.count(key) > 1}
                assert duplicates == set()


def test_unknown_initial_language_falls_back_to_arabic():
    translator = Translator("xx")
    assert translator.language == "ar"
