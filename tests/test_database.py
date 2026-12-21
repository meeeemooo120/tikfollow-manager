"""Database schema, constraints and seeding tests (PRD sections 10 & 14)."""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import inspect, select, text
from sqlalchemy.exc import IntegrityError

from app.constants import (
    ACTIVE_OPERATION_STATUSES,
    APPROVED_KEYWORDS,
    AuthorizationStatus,
    OPERATION_STATUSES,
    OPERATION_TYPES,
    SettingKey,
)
from app.context import create_context
from app.database import seed_defaults, utcnow
from app.database.models import (
    AppSetting,
    DataSource,
    DiscoveredAccount,
    OperationLog,
    OperationQueue,
    ProviderCapability,
    SearchKeyword,
)
from app.providers.base_provider import ProviderCapabilitySpec

EXPECTED_TABLES = {
    "app_settings",
    "data_sources",
    "discovered_accounts",
    "operation_logs",
    "operation_queue",
    "provider_capabilities",
    "search_keywords",
}


def _add_account(db, username: str = "alice") -> int:
    with db.session() as session:
        account = DiscoveredAccount(username=username)
        session.add(account)
        session.flush()
        return account.id


# --------------------------------------------------------------------- schema
def test_create_all_builds_every_prd_table(context):
    assert EXPECTED_TABLES.issubset(set(context.database.table_names()))
    assert context.paths.db_path.exists()


def test_foreign_keys_are_enabled_on_every_connection(context):
    with context.database.session() as session:
        assert session.execute(text("PRAGMA foreign_keys")).scalar() == 1


def test_partial_unique_index_for_active_operations_exists(context):
    indexes = {index["name"]: index for index in inspect(context.database.engine).get_indexes("operation_queue")}
    assert "uq_operation_queue_active_account" in indexes
    assert bool(indexes["uq_operation_queue_active_account"]["unique"]) is True
    assert indexes["uq_operation_queue_active_account"]["column_names"] == ["account_id"]


def test_create_context_creates_local_directories_and_schema_version(tmp_path):
    ctx = create_context(tmp_path / "fresh")
    try:
        for directory in (ctx.paths.data_dir, ctx.paths.backup_dir, ctx.paths.exports_dir, ctx.paths.logs_dir):
            assert directory.is_dir()
        assert ctx.paths.db_path.exists()
        assert ctx.settings.get(SettingKey.SCHEMA_VERSION.value) == "1"
    finally:
        ctx.close()


# --------------------------------------------------------------------- seeding
def test_seed_inserts_all_approved_keywords(context):
    with context.database.session() as session:
        rows = session.scalars(select(SearchKeyword).order_by(SearchKeyword.id)).all()
        assert [(row.keyword, row.language) for row in rows] == list(APPROVED_KEYWORDS)
        assert len(rows) == 15
        assert sum(1 for row in rows if row.language == "ar") == 8
        assert sum(1 for row in rows if row.language == "en") == 7
        assert all(row.enabled for row in rows)


def test_seed_is_idempotent(context):
    with context.database.session() as session:
        seed_defaults(session)
        seed_defaults(session)
        assert len(session.scalars(select(SearchKeyword)).all()) == 15
        assert len(session.scalars(select(ProviderCapability)).all()) == 8
        assert len(session.scalars(select(DataSource)).all()) == 2
        setting_keys = session.scalars(select(AppSetting.setting_key)).all()
        assert len(setting_keys) == len(set(setting_keys))


def test_seed_keeps_user_changes(context, tmp_path):
    context.settings.set_language("en")
    target = next(kw for kw in context.keywords.list_keywords() if kw.keyword == "F4F")
    context.keywords.delete_keyword(target.id)
    context.keywords.add_keyword("Custom Keyword", "en")

    fresh_ctx = create_context(tmp_path / "data")
    try:
        with fresh_ctx.database.session() as session:
            seed_defaults(session)
        assert fresh_ctx.settings.get_language() == "en"
        keywords = {kw.keyword for kw in fresh_ctx.keywords.list_keywords()}
        assert "F4F" not in keywords  # deleted default is not resurrected
        assert "Custom Keyword" in keywords
        assert len(keywords) == 15  # 14 remaining defaults + 1 custom
    finally:
        fresh_ctx.close()


def test_official_provider_is_seeded_as_unauthorized_and_unsupported(context):
    with context.database.session() as session:
        source = session.scalar(select(DataSource).where(DataSource.source_name == "official_tiktok"))
        assert source is not None
        assert source.source_type == "official_api"
        assert source.enabled is False
        assert source.authorization_status == AuthorizationStatus.NOT_AUTHORIZED.value

        capabilities = session.scalars(
            select(ProviderCapability).where(ProviderCapability.provider_name == "official_tiktok")
        ).all()
        assert {cap.capability_name for cap in capabilities} == {
            "discover_accounts",
            "read_account",
            "follow",
            "unfollow",
        }
        assert all(cap.is_supported is False for cap in capabilities)
        assert all(cap.authorization_status == "not_authorized" for cap in capabilities)
        assert all(cap.verified_at is None for cap in capabilities)


# ---------------------------------------------------------------- constraints
def test_username_is_unique_and_must_be_normalized(context):
    _add_account(context.database, "alice")

    with pytest.raises(IntegrityError):
        _add_account(context.database, "alice")  # exact duplicate

    with pytest.raises(IntegrityError):
        _add_account(context.database, "Alice")  # uppercase rejected by normalization check

    assert _add_account(context.database, "alice.2") > 0


def test_account_optional_fields_can_be_null_and_invalid_values_rejected(context):
    account_id = _add_account(context.database, "minimal.account")
    with context.database.session() as session:
        row = session.get(DiscoveredAccount, account_id)
        assert row.display_name is None
        assert row.bio is None
        assert row.country is None
        assert row.account_type is None
        assert row.followers_count is None
        assert row.relevance_score is None
        assert row.classification is None
        assert row.source_id is None

    with pytest.raises(IntegrityError):
        with context.database.session() as session:
            session.add(DiscoveredAccount(username="bad.type", account_type="robot"))
            session.flush()

    with pytest.raises(IntegrityError):
        with context.database.session() as session:
            session.add(DiscoveredAccount(username="bad.score", relevance_score=150))
            session.flush()

    with pytest.raises(IntegrityError):
        with context.database.session() as session:
            session.add(DiscoveredAccount(username="bad.class", classification="excellent"))
            session.flush()


def test_keyword_is_unique_case_insensitively_and_blank_rejected(context):
    with pytest.raises(IntegrityError):
        with context.database.session() as session:
            session.add(SearchKeyword(keyword="follow back", language="en", enabled=True))
            session.flush()

    with pytest.raises(IntegrityError):
        with context.database.session() as session:
            session.add(SearchKeyword(keyword="   ", language="en", enabled=True))
            session.flush()


def test_operation_type_and_status_are_constrained(context):
    account_id = _add_account(context.database)

    with pytest.raises(IntegrityError):
        with context.database.session() as session:
            session.add(OperationQueue(account_id=account_id, operation_type="like", status="queued"))
            session.flush()

    with pytest.raises(IntegrityError):
        with context.database.session() as session:
            session.add(OperationQueue(account_id=account_id, operation_type="follow", status="done"))
            session.flush()

    assert set(ACTIVE_OPERATION_STATUSES) <= set(OPERATION_STATUSES)
    assert set(OPERATION_TYPES) == {"follow", "unfollow"}


def test_operation_requires_existing_account(context):
    with pytest.raises(IntegrityError):
        with context.database.session() as session:
            session.add(OperationQueue(account_id=999_999, operation_type="follow", status="queued"))
            session.flush()


@pytest.mark.parametrize("first_status", ACTIVE_OPERATION_STATUSES)
def test_only_one_active_operation_per_account(context, first_status):
    account_id = _add_account(context.database, f"user.{first_status}")

    with context.database.session() as session:
        session.add(OperationQueue(account_id=account_id, operation_type="follow", status=first_status))

    # Same type again while active -> rejected.
    with pytest.raises(IntegrityError):
        with context.database.session() as session:
            session.add(OperationQueue(account_id=account_id, operation_type="follow", status="queued"))
            session.flush()

    # Opposite type while active -> also rejected (no Follow/Unfollow conflict).
    with pytest.raises(IntegrityError):
        with context.database.session() as session:
            session.add(OperationQueue(account_id=account_id, operation_type="unfollow", status="queued"))
            session.flush()


def test_new_operation_allowed_after_previous_becomes_terminal(context):
    account_id = _add_account(context.database, "terminal.user")

    with context.database.session() as session:
        first = OperationQueue(account_id=account_id, operation_type="unfollow", status="queued")
        session.add(first)
        session.flush()
        first_id = first.id

    with context.database.session() as session:
        row = session.get(OperationQueue, first_id)
        row.status = "cancelled"
        row.completed_at = utcnow()

    with context.database.session() as session:
        session.add(OperationQueue(account_id=account_id, operation_type="follow", status="queued"))

    with context.database.session() as session:
        rows = session.scalars(
            select(OperationQueue).where(OperationQueue.account_id == account_id).order_by(OperationQueue.id)
        ).all()
        assert [(row.operation_type, row.status) for row in rows] == [
            ("unfollow", "cancelled"),
            ("follow", "queued"),
        ]


def test_operation_logs_are_stored_and_validated(context):
    account_id = _add_account(context.database, "logged.user")
    with context.database.session() as session:
        operation = OperationQueue(account_id=account_id, operation_type="follow", status="queued")
        session.add(operation)
        session.flush()
        log = OperationLog(
            operation_id=operation.id,
            event_type="created",
            previous_status=None,
            new_status="queued",
            details="queued by test",
        )
        session.add(log)
        session.flush()
        operation_id = operation.id

    with context.database.session() as session:
        logs = session.scalars(select(OperationLog).where(OperationLog.operation_id == operation_id)).all()
        assert len(logs) == 1
        assert logs[0].new_status == "queued"
        assert logs[0].previous_status is None

    with pytest.raises(IntegrityError):
        with context.database.session() as session:
            session.add(
                OperationLog(
                    operation_id=operation_id,
                    event_type="bad",
                    previous_status="queued",
                    new_status="teleported",
                )
            )
            session.flush()

    with pytest.raises(IntegrityError):
        with context.database.session() as session:
            session.add(OperationLog(operation_id=999_999, event_type="orphan", new_status="queued"))
            session.flush()


# ----------------------------------------------------------- provider manifest
def test_provider_capability_contract_requires_verified_authorization():
    with pytest.raises(ValueError):
        ProviderCapabilitySpec("follow", is_supported=True, authorization_status="not_authorized")

    with pytest.raises(ValueError):
        ProviderCapabilitySpec("follow", is_supported=True, authorization_status="authorized", verified_at=None)

    with pytest.raises(ValueError):
        ProviderCapabilitySpec("like", is_supported=False)

    verified = ProviderCapabilitySpec(
        "follow", is_supported=True, authorization_status="authorized", verified_at=utcnow() - timedelta(days=1)
    )
    assert verified.is_supported is True


def test_authorized_file_source_is_seeded_with_discovery_only(context):
    with context.database.session() as session:
        source = session.scalar(
            select(DataSource).where(DataSource.source_name == "authorized_file_import")
        )
        assert source is not None
        assert source.source_type == "local_file"
        assert source.enabled is True
        assert source.authorization_status == "authorized"

        capabilities = {
            cap.capability_name: cap
            for cap in session.scalars(
                select(ProviderCapability).where(
                    ProviderCapability.provider_name == "authorized_file_import"
                )
            )
        }
        assert set(capabilities) == {"discover_accounts", "read_account", "follow", "unfollow"}
        discovery = capabilities["discover_accounts"]
        assert discovery.is_supported is True
        assert discovery.authorization_status == "authorized"
        assert discovery.verified_at is not None
        for name in ("read_account", "follow", "unfollow"):
            assert capabilities[name].is_supported is False
            assert capabilities[name].authorization_status == "not_authorized"


def test_official_provider_declares_nothing_supported():
    from app.providers import AuthorizedFileImportAdapter, OfficialTikTokProvider, get_builtin_providers

    providers = {provider.provider_name: provider for provider in get_builtin_providers()}
    assert set(providers) == {"official_tiktok", "authorized_file_import"}

    official = providers["official_tiktok"]
    assert isinstance(official, OfficialTikTokProvider)
    assert official.is_enabled() is False
    assert official.authorization_status == "not_authorized"
    assert all(cap.is_supported is False for cap in official.capabilities())
    assert official.supports("follow") is False
    assert official.supports("unfollow") is False
    assert official.supports("discover_accounts") is False

    local_file = providers["authorized_file_import"]
    assert isinstance(local_file, AuthorizedFileImportAdapter)
    assert local_file.source_type == "local_file"
    assert local_file.is_enabled() is True
    assert local_file.supports("discover_accounts") is True
    for capability in ("read_account", "follow", "unfollow"):
        assert local_file.supports(capability) is False
