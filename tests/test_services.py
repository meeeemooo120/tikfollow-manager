"""Service-layer tests: keywords, settings, dashboard stats and provider status."""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import select

from app.constants import OperationStatus, OperationType, RelevanceClass
from app.context import create_context
from app.database.models import DiscoveredAccount, OperationQueue, utcnow
from app.services.keyword_service import (
    DuplicateKeywordError,
    InvalidKeywordError,
    KeywordNotFoundError,
    detect_language,
    normalize_keyword,
)


def _add_account(db, username: str, **fields) -> int:
    with db.session() as session:
        account = DiscoveredAccount(username=username, **fields)
        session.add(account)
        session.flush()
        return account.id


def _add_operation(db, account_id: int, operation_type: str, status: str, **fields) -> int:
    with db.session() as session:
        operation = OperationQueue(account_id=account_id, operation_type=operation_type, status=status, **fields)
        session.add(operation)
        session.flush()
        return operation.id


# -------------------------------------------------------------------- keywords
def test_keyword_helpers_normalize_and_detect_language():
    assert normalize_keyword("  Follow   Back  ") == "Follow Back"
    assert detect_language("فولو باك") == "ar"
    assert detect_language("Follow Back") == "en"
    assert detect_language("F4F") == "en"


def test_keyword_service_add_list_toggle_delete(context):
    service = context.keywords
    assert len(service.list_keywords()) == 15

    arabic = service.add_keyword("  متابعة   فورية ")
    assert arabic.keyword == "متابعة فورية"
    assert arabic.language == "ar"
    assert arabic.enabled is True

    english = service.add_keyword("Daily Follow", "en")
    assert english.language == "en"

    # Duplicate regardless of case / extra whitespace is rejected.
    with pytest.raises(DuplicateKeywordError):
        service.add_keyword("daily   follow")

    # Blank and over-long keywords are rejected.
    with pytest.raises(InvalidKeywordError):
        service.add_keyword("   ")
    with pytest.raises(InvalidKeywordError):
        service.add_keyword("x" * 121)
    with pytest.raises(InvalidKeywordError):
        service.add_keyword("Valid", "fr")

    # Toggle enabled state.
    disabled = service.set_enabled(arabic.id, False)
    assert disabled.enabled is False
    assert all(kw.id != arabic.id for kw in service.list_keywords(enabled_only=True))
    assert any(kw.id == arabic.id for kw in service.list_keywords())

    # Update keyword text and language.
    updated = service.update_keyword(english.id, keyword="Daily Follow Back", language="en", enabled=False)
    assert updated.keyword == "Daily Follow Back"
    assert updated.enabled is False
    with pytest.raises(DuplicateKeywordError):
        service.update_keyword(english.id, keyword="follow back")  # exists among seeded keywords
    with pytest.raises(InvalidKeywordError):
        service.update_keyword(english.id, language="de")
    with pytest.raises(KeywordNotFoundError):
        service.update_keyword(999_999, enabled=True)

    # Delete.
    service.delete_keyword(arabic.id)
    assert service.get(arabic.id) is None
    with pytest.raises(KeywordNotFoundError):
        service.delete_keyword(arabic.id)


def test_explicit_keyword_language_overrides_detection(context):
    keyword = context.keywords.add_keyword("كلمة إنجليزية", "en")
    assert keyword.language == "en"


# -------------------------------------------------------------------- settings
def test_settings_defaults_are_seeded(context):
    defaults = context.settings.get_search_defaults()
    assert defaults.country == "all"
    assert defaults.target_account_type == "personal"
    assert defaults.field == "all"
    assert defaults.languages == ("ar", "en")
    assert defaults.deduplicate is True
    assert context.settings.get_language() == "ar"
    assert context.translator.language == "ar"


def test_language_setting_is_validated_and_persisted_across_restart(tmp_path):
    ctx = create_context(tmp_path / "profile")
    try:
        ctx.settings.set_language("en")
        assert ctx.settings.get_language() == "en"
        with pytest.raises(ValueError):
            ctx.settings.set_language("fr")
    finally:
        ctx.close()

    reopened = create_context(tmp_path / "profile")
    try:
        assert reopened.settings.get_language() == "en"
        assert reopened.translator.language == "en"
        assert reopened.translator.is_rtl is False
    finally:
        reopened.close()


def test_search_defaults_update_and_validation(context):
    settings = context.settings
    settings.set_target_account_type("business")
    settings.set_search_deduplicate(False)
    updated = settings.get_search_defaults()
    assert updated.target_account_type == "business"
    assert updated.deduplicate is False
    with pytest.raises(ValueError):
        settings.set_target_account_type("robot")


# -------------------------------------------------------------------- providers
def test_provider_service_reports_official_connector_as_unsupported(context):
    providers = context.providers
    capabilities = providers.list_capabilities()
    assert [cap.capability_name for cap in capabilities] == [
        "discover_accounts",
        "read_account",
        "follow",
        "unfollow",
    ]
    assert all(cap.is_supported is False for cap in capabilities)
    assert all(cap.authorization_status == "not_authorized" for cap in capabilities)
    assert providers.is_operation_supported(OperationType.FOLLOW.value) is False
    assert providers.is_operation_supported(OperationType.UNFOLLOW.value) is False
    assert providers.is_operation_supported("like") is False
    assert providers.any_execution_supported() is False

    sources = {source.source_name: source for source in providers.list_data_sources()}
    assert set(sources) == {"official_tiktok", "authorized_file_import"}
    assert sources["official_tiktok"].enabled is False
    assert sources["official_tiktok"].authorization_status == "not_authorized"
    assert sources["authorized_file_import"].enabled is True
    assert sources["authorized_file_import"].authorization_status == "authorized"
    assert sources["authorized_file_import"].source_type == "local_file"


# -------------------------------------------------------------------- dashboard
def test_dashboard_stats_are_zero_on_fresh_database(context):
    stats = context.dashboard.get_stats()
    assert stats.total_accounts == 0
    assert stats.follow_back_accounts == 0
    assert stats.high_relevance_accounts == 0
    assert stats.follow_queue_count == 0
    assert stats.unfollow_queue_count == 0
    assert stats.succeeded_operations == 0
    assert stats.failed_operations == 0
    assert stats.unsupported_operations == 0
    assert stats.last_discovery_at is None
    assert stats.total_keywords == 15
    assert stats.active_keywords == 15


def test_dashboard_stats_reflect_real_rows(context):
    db = context.database
    now = utcnow()

    acc1 = _add_account(
        db,
        "high.user",
        discovery_keyword="Follow Back",
        relevance_score=88.0,
        classification=RelevanceClass.HIGH.value,
        last_seen_at=now - timedelta(hours=3),
    )
    acc2 = _add_account(
        db,
        "medium.user",
        discovery_keyword="F4F",
        relevance_score=65.0,
        classification=RelevanceClass.MEDIUM.value,
        last_seen_at=now - timedelta(hours=1),  # most recent sighting
    )
    acc3 = _add_account(
        db, "unfollow.user", discovery_keyword="فولو باك", last_seen_at=now - timedelta(hours=2)
    )
    acc4 = _add_account(db, "unsupported.user", last_seen_at=now - timedelta(hours=4))

    _add_operation(db, acc1, "follow", OperationStatus.AWAITING_AUTHORIZED_PROVIDER.value)
    _add_operation(db, acc2, "follow", OperationStatus.SUCCEEDED.value, completed_at=now)
    _add_operation(db, acc2, "unfollow", OperationStatus.FAILED.value, error_message="network")
    _add_operation(db, acc3, "unfollow", OperationStatus.QUEUED.value, reason="inactive")
    _add_operation(db, acc4, "follow", OperationStatus.UNSUPPORTED.value, reason="no official API")

    # Disable one keyword and add another disabled one.
    first = context.keywords.list_keywords()[0]
    context.keywords.set_enabled(first.id, False)
    disabled = context.keywords.add_keyword("كلمة موقوفة")
    context.keywords.set_enabled(disabled.id, False)

    stats = context.dashboard.get_stats()
    assert stats.total_accounts == 4
    assert stats.follow_back_accounts == 3  # acc4 has no discovery keyword
    assert stats.high_relevance_accounts == 1
    # Queue counts reflect every account currently prepared in each queue
    # (non-removed entries regardless of status).
    assert stats.follow_queue_count == 3  # awaiting + succeeded + unsupported
    assert stats.unfollow_queue_count == 2  # failed + queued
    assert stats.succeeded_operations == 1
    assert stats.failed_operations == 1
    assert stats.unsupported_operations == 1
    assert stats.last_discovery_at == now - timedelta(hours=1)
    assert stats.total_keywords == 16
    assert stats.active_keywords == 14


# --------------------------------------------------------------- operation query
def test_operation_query_lists_real_rows_filtered_and_ordered(context):
    db = context.database
    acc1 = _add_account(db, "first.user", profile_url="https://www.tiktok.com/@first.user", relevance_score=81.5)
    acc2 = _add_account(db, "second.user")
    t0 = utcnow()

    _add_operation(db, acc1, "follow", "queued", reason="candidate", created_at=t0 - timedelta(minutes=10))
    _add_operation(
        db,
        acc2,
        "unfollow",
        "unsupported",
        reason="inactive",
        created_at=t0,
        result_message="not executed",
    )

    rows = context.operations.list_operations()
    assert [row.username for row in rows] == ["second.user", "first.user"]  # newest first
    assert rows[1].profile_url == "https://www.tiktok.com/@first.user"
    assert rows[1].relevance_score == 81.5
    assert rows[1].reason == "candidate"
    assert rows[1].status == "queued"
    assert rows[0].operation_type == "unfollow"
    assert rows[0].result_message == "not executed"

    follow_rows = context.operations.list_operations("follow")
    assert [row.username for row in follow_rows] == ["first.user"]
    assert context.operations.list_operations("unfollow")[0].username == "second.user"

    with pytest.raises(ValueError):
        context.operations.list_operations("like")


def test_operation_query_returns_empty_list_without_operations(context):
    assert context.operations.list_operations() == []


def test_database_sessions_rollback_on_error(context):
    from app.database.models import OperationQueue

    account_id = _add_account(context.database, "rollback.user")
    with pytest.raises(RuntimeError):
        with context.database.session() as session:
            session.add(OperationQueue(account_id=account_id, operation_type="follow", status="queued"))
            session.flush()
            raise RuntimeError("boom")

    with context.database.session() as session:
        assert session.scalars(select(OperationQueue)).all() == []
