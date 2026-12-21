"""Connector service tests: config, OAuth flow, capability sync, disconnect."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timedelta
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import pytest
from sqlalchemy import select

from app.constants import SettingKey
from app.core.operation_manager import OperationManager
from app.database.models import AppSetting, DataSource, DiscoveredAccount, ProviderCapability
from app.database.seed import seed_defaults
from app.providers.official_connector import (
    ConnectorError,
    ConnectorNotConfiguredError,
    OAuthError,
    OfficialTikTokConnector,
)
from app.providers.transport import HttpResponse, TransportError
from app.security.credential_manager import (
    SERVICE_NAME,
    CredentialManager,
    InMemoryCredentialStore,
)
from app.services.connector_service import (
    READ_ACCOUNT_AUTHORIZED_NOTE,
    READ_ACCOUNT_UNAVAILABLE_NOTE,
    ConnectorService,
)
from app.services.provider_service import ProviderService

NOW = datetime(2026, 12, 21, 12, 0, 0)
CLIENT_KEY = "aw_client_key_123"
SECRET = "super_secret_value_123"
REDIRECT = "http://127.0.0.1:51234/callback"
ACCESS = "act.access-token-1"
REFRESH = "rft.refresh-token-1"


class Clock:
    def __init__(self, now: datetime = NOW) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kwargs) -> None:
        self.now += timedelta(**kwargs)


class FakeTransport:
    def __init__(self) -> None:
        self.calls: list[SimpleNamespace] = []
        self.responses: list[object] = []

    def queue(self, response):
        self.responses.append(response)
        return self

    def queue_json(self, body, status: int = 200, headers: dict | None = None):
        return self.queue(HttpResponse(status=status, body=body, headers=headers or {}))

    def request(self, method, url, *, headers=None, data=None, json_body=None, timeout=15.0):
        self.calls.append(
            SimpleNamespace(
                method=method,
                url=url,
                headers=dict(headers or {}),
                data=dict(data or {}),
                json_body=json_body,
            )
        )
        if not self.responses:
            raise AssertionError("Unexpected HTTP request in test")
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


def _token_payload(**overrides):
    payload = {
        "access_token": ACCESS,
        "expires_in": 7200,
        "refresh_token": REFRESH,
        "refresh_expires_in": 15_552_000,
        "open_id": "open-1",
        "scope": "user.info.basic,user.info.stats",
        "token_type": "Bearer",
    }
    payload.update(overrides)
    return payload


def _profile_payload(display_name: str = "Alice", **overrides):
    user = {
        "open_id": "open-1",
        "display_name": display_name,
        "avatar_url": "https://img.example/a.jpg",
        "follower_count": 1200,
        "following_count": 300,
        "likes_count": 50,
        "video_count": 7,
    }
    user.update(overrides)
    return {"data": {"user": user}, "error": {"code": "ok", "message": ""}}


def _service(
    context,
    *,
    transport: FakeTransport | None = None,
    store: InMemoryCredentialStore | None = None,
    clock: Clock | None = None,
) -> tuple[ConnectorService, FakeTransport, InMemoryCredentialStore, Clock]:
    transport = transport or FakeTransport()
    store = store or InMemoryCredentialStore()
    clock = clock or Clock()
    credentials = CredentialManager(store)
    connector = OfficialTikTokConnector(transport, clock=clock)
    service = ConnectorService(
        context.database,
        context.settings,
        context.providers,
        credentials,
        connector=connector,
        clock=clock,
    )
    return service, transport, store, clock


def _configure(service: ConnectorService):
    return service.save_config(
        client_key=CLIENT_KEY,
        client_secret=SECRET,
        redirect_uri=REDIRECT,
        scopes=("user.info.basic", "user.info.stats"),
    )


def _connect(service: ConnectorService, transport: FakeTransport, *, profile: dict | None = None):
    url = service.start_oauth()
    state = parse_qs(urlparse(url).query)["state"][0]
    transport.queue_json(_token_payload())
    transport.queue_json(profile if profile is not None else _profile_payload())
    return service.complete_oauth("auth-code-1", state)


def _capability(context, name: str) -> ProviderCapability:
    with context.database.session() as session:
        row = session.scalar(
            select(ProviderCapability).where(
                ProviderCapability.provider_name == "official_tiktok",
                ProviderCapability.capability_name == name,
            )
        )
        assert row is not None
        return row


def _official_source(context) -> DataSource:
    with context.database.session() as session:
        row = session.scalar(select(DataSource).where(DataSource.source_name == "official_tiktok"))
        assert row is not None
        return row


def _setting_values(context) -> list[str]:
    with context.database.session() as session:
        return [str(row.setting_value or "") for row in session.scalars(select(AppSetting))]


def _account(context, username: str = "alice.fb") -> int:
    with context.database.session() as session:
        account = DiscoveredAccount(
            username=username,
            profile_url=f"https://www.tiktok.com/@{username}",
            relevance_score=80.0,
            classification="high",
        )
        session.add(account)
        session.flush()
        return account.id


# --------------------------------------------------------------- fresh state
def test_fresh_service_is_not_configured_and_keeps_everything_unsupported(context):
    service, transport, store, _clock = _service(context)
    status = service.get_status()

    assert status.state == "not_configured"
    assert status.configured is False and status.connected is False
    assert status.has_client_secret is False
    assert status.client_key == ""
    assert status.redirect_uri == "http://localhost:8765/callback"
    assert status.scopes == ("user.info.basic",)
    assert status.last_error is None
    assert store.get_secret(SERVICE_NAME, "official_tiktok.session") is None

    source = _official_source(context)
    assert source.enabled is False
    assert source.authorization_status == "not_authorized"
    assert source.last_error is None and source.last_checked_at is None
    for name in ("discover_accounts", "read_account", "follow", "unfollow"):
        capability = _capability(context, name)
        assert capability.is_supported is False
        assert capability.authorization_status == "not_authorized"
        assert capability.verified_at is None
    assert _capability(context, "read_account").notes == READ_ACCOUNT_UNAVAILABLE_NOTE
    assert ProviderService(context.database).is_capability_supported("read_account") is False
    assert ProviderService(context.database).is_operation_supported("follow") is False
    assert transport.calls == []
    # sync on a brand-new context never invents tokens
    assert service.executor_for("follow") is None and service.executor_for("unfollow") is None


# ---------------------------------------------------------- configuration
def test_save_config_validates_every_field_without_side_effects(context):
    service, _transport, store, _clock = _service(context)

    with pytest.raises(ConnectorError) as excinfo:
        service.save_config(client_key="x", client_secret=SECRET, redirect_uri=REDIRECT, scopes="user.info.basic")
    assert excinfo.value.code == "invalid_client_key"

    with pytest.raises(ConnectorError) as excinfo:
        service.save_config(client_key=CLIENT_KEY, client_secret=None, redirect_uri=REDIRECT, scopes="user.info.basic")
    assert excinfo.value.code == "invalid_client_secret"

    with pytest.raises(ConnectorError) as excinfo:
        service.save_config(client_key=CLIENT_KEY, client_secret=SECRET, redirect_uri="https://example.com:51234/cb", scopes="user.info.basic")
    assert excinfo.value.code == "invalid_redirect_uri"

    for bad_redirect in (
        "https://127.0.0.1:51234/callback",
        "http://localhost/callback",
        "http://localhost:51234/callback?x=1",
        "http://localhost:51234/callback#frag",
    ):
        with pytest.raises(ConnectorError) as excinfo:
            service.save_config(client_key=CLIENT_KEY, client_secret=SECRET, redirect_uri=bad_redirect, scopes="user.info.basic")
        assert excinfo.value.code == "invalid_redirect_uri"

    for bad_scopes in ("", "user.info.stats", "user.info.basic,follow.everything"):
        with pytest.raises(ConnectorError) as excinfo:
            service.save_config(client_key=CLIENT_KEY, client_secret=SECRET, redirect_uri=REDIRECT, scopes=bad_scopes)
        assert excinfo.value.code == "invalid_scopes"

    # Nothing was persisted by any failed attempt.
    assert len(store) == 0
    assert service.get_status().state == "not_configured"
    assert context.settings.get(SettingKey.OFFICIAL_CLIENT_KEY.value) == ""
    assert context.settings.get(SettingKey.OFFICIAL_REDIRECT_URI.value) == "http://localhost:8765/callback"


def test_save_config_stores_secret_in_credential_store_not_settings(context):
    service, _transport, store, _clock = _service(context)
    config = _configure(service)

    assert config.is_complete is True
    assert SECRET not in repr(config)
    assert context.settings.get(SettingKey.OFFICIAL_CLIENT_KEY.value) == CLIENT_KEY
    assert context.settings.get(SettingKey.OFFICIAL_REDIRECT_URI.value) == REDIRECT
    assert context.settings.get(SettingKey.OFFICIAL_SCOPES.value) == "user.info.basic,user.info.stats"
    assert store.get_secret(SERVICE_NAME, "official_tiktok.client_secret") == SECRET
    # The secret must never appear in app_settings.
    assert all(SECRET not in value for value in _setting_values(context))

    status = service.get_status()
    assert status.state == "not_connected"
    assert status.configured is True and status.has_client_secret is True
    assert status.client_key == CLIENT_KEY and status.redirect_uri == REDIRECT
    assert status.scopes == ("user.info.basic", "user.info.stats")
    assert status.last_error is None
    assert SECRET not in repr(status)

    source = _official_source(context)
    assert source.enabled is True
    assert source.authorization_status == "pending"
    read_cap = _capability(context, "read_account")
    assert read_cap.is_supported is False
    assert read_cap.authorization_status == "pending"
    assert read_cap.verified_at is None
    assert read_cap.notes == READ_ACCOUNT_UNAVAILABLE_NOTE
    for name in ("discover_accounts", "follow", "unfollow"):
        assert _capability(context, name).is_supported is False
        assert _capability(context, name).authorization_status == "not_authorized"

    # Saving again without a secret keeps the stored one.
    service.save_config(client_key=CLIENT_KEY, client_secret=None, redirect_uri=REDIRECT, scopes="user.info.basic")
    assert store.get_secret(SERVICE_NAME, "official_tiktok.client_secret") == SECRET
    assert context.settings.get(SettingKey.OFFICIAL_SCOPES.value) == "user.info.basic"
    # Blank secret behaves like "keep existing".
    service.save_config(client_key=CLIENT_KEY, client_secret="   ", redirect_uri=REDIRECT, scopes="user.info.basic")
    assert store.get_secret(SERVICE_NAME, "official_tiktok.client_secret") == SECRET
    # Providing a new secret replaces it.
    service.save_config(
        client_key=CLIENT_KEY,
        client_secret="new_secret_value_456",
        redirect_uri=REDIRECT,
        scopes="user.info.basic",
    )
    assert store.get_secret(SERVICE_NAME, "official_tiktok.client_secret") == "new_secret_value_456"
    assert all(SECRET not in value and "new_secret_value_456" not in value for value in _setting_values(context))


# ---------------------------------------------------------------- OAuth flow
def test_oauth_complete_connects_and_syncs_only_own_profile_read(context):
    service, transport, store, _clock = _service(context)
    _configure(service)
    status = _connect(service, transport)

    assert status.state == "connected" and status.connected is True
    assert status.open_id == "open-1"
    assert status.display_name == "Alice"  # fetched via Display API with basic scope
    assert status.username is None  # profile scope not requested
    assert status.granted_scopes == ("user.info.basic", "user.info.stats")
    assert status.verified_at == NOW
    assert status.expires_at == NOW + timedelta(seconds=7200)
    assert status.last_error is None

    # HTTP sequence: code exchange then own-profile read with the bearer token.
    assert len(transport.calls) == 2
    token_call, profile_call = transport.calls
    assert token_call.method == "POST" and token_call.url.endswith("/v2/oauth/token/")
    assert token_call.data["grant_type"] == "authorization_code"
    assert token_call.data["code"] == "auth-code-1"
    assert "code_verifier" in token_call.data
    assert profile_call.method == "GET" and "/v2/user/info/" in profile_call.url
    assert profile_call.headers["Authorization"] == f"Bearer {ACCESS}"

    # Tokens are stored as a JSON session in the credential store, not settings.
    raw_session = store.get_secret(SERVICE_NAME, "official_tiktok.session")
    assert raw_session is not None
    parsed = json.loads(raw_session)
    assert parsed["access_token"] == ACCESS and parsed["refresh_token"] == REFRESH
    assert parsed["verified_at"] == NOW.isoformat()
    assert all(ACCESS not in value and REFRESH not in value for value in _setting_values(context))

    # Effective capabilities: only own-profile read becomes supported + authorized.
    read_cap = _capability(context, "read_account")
    assert read_cap.is_supported is True
    assert read_cap.authorization_status == "authorized"
    assert read_cap.verified_at == NOW
    assert read_cap.notes == READ_ACCOUNT_AUTHORIZED_NOTE
    for name in ("discover_accounts", "follow", "unfollow"):
        capability = _capability(context, name)
        assert capability.is_supported is False
        assert capability.authorization_status == "not_authorized"
        assert capability.verified_at is None
    providers = ProviderService(context.database)
    assert providers.is_capability_supported("read_account") is True
    assert providers.is_operation_supported("follow") is False
    assert providers.is_operation_supported("unfollow") is False
    source = _official_source(context)
    assert source.enabled is True
    assert source.authorization_status == "authorized"
    assert source.last_checked_at == NOW and source.last_error is None


def test_oauth_denied_state_mismatch_and_missing_code(context):
    service, transport, store, _clock = _service(context)
    _configure(service)

    # User denied consent at TikTok.
    service.start_oauth()
    with pytest.raises(OAuthError) as excinfo:
        service.complete_oauth(None, None, error="access_denied")
    assert excinfo.value.code == "oauth_denied"
    status = service.get_status()
    assert status.state == "not_connected" and status.last_error == "oauth_denied"
    assert store.get_secret(SERVICE_NAME, "official_tiktok.session") is None
    assert transport.calls == []

    # Some other OAuth error.
    service.start_oauth()
    with pytest.raises(OAuthError) as excinfo:
        service.complete_oauth(None, None, error="server_error")
    assert excinfo.value.code == "oauth_error"

    # State mismatch: no token request is made.
    url = service.start_oauth()
    state = parse_qs(urlparse(url).query)["state"][0]
    with pytest.raises(OAuthError) as excinfo:
        service.complete_oauth("auth-code", state + "tampered")
    assert excinfo.value.code == "oauth_state_mismatch"
    assert transport.calls == []

    # Missing code.
    url = service.start_oauth()
    state = parse_qs(urlparse(url).query)["state"][0]
    with pytest.raises(OAuthError) as excinfo:
        service.complete_oauth("   ", state)
    assert excinfo.value.code == "oauth_code_missing"

    # Reusing a consumed flow state.
    url = service.start_oauth()
    state = parse_qs(urlparse(url).query)["state"][0]
    transport.queue_json(_token_payload())
    transport.queue_json(_profile_payload())
    service.complete_oauth("auth-code-ok", state)
    with pytest.raises(OAuthError) as excinfo:
        service.complete_oauth("auth-code-ok", state)
    assert excinfo.value.code == "oauth_flow_not_started"

    # Nothing was authorized by the failed attempts beyond the final success.
    assert ProviderService(context.database).is_operation_supported("follow") is False


def test_oauth_not_configured_and_token_exchange_failure(context):
    service, transport, store, _clock = _service(context)
    with pytest.raises(ConnectorNotConfiguredError) as excinfo:
        service.start_oauth()
    assert excinfo.value.code == "not_configured"
    with pytest.raises(ConnectorNotConfiguredError) as excinfo:
        service.complete_oauth("code", "state")
    assert excinfo.value.code == "not_configured"

    _configure(service)
    url = service.start_oauth()
    state = parse_qs(urlparse(url).query)["state"][0]
    transport.queue_json({"error": "invalid_request", "error_description": "wrong redirect"}, status=400)
    with pytest.raises(OAuthError) as excinfo:
        service.complete_oauth("auth-code-1", state)
    assert excinfo.value.code == "token_exchange_failed"
    assert SECRET not in str(excinfo.value) and "auth-code-1" not in str(excinfo.value)

    status = service.get_status()
    assert status.state == "not_connected" and status.last_error == "token_exchange_failed"
    assert store.get_secret(SERVICE_NAME, "official_tiktok.session") is None
    assert _capability(context, "read_account").is_supported is False
    assert _official_source(context).last_error == "token_exchange_failed"


def test_oauth_connected_without_basic_scope_does_not_enable_read_capability(context):
    service, transport, _store, _clock = _service(context)
    _configure(service)
    url = service.start_oauth()
    state = parse_qs(urlparse(url).query)["state"][0]
    transport.queue_json(_token_payload(scope="user.info.stats"))  # user granted only stats
    status = service.complete_oauth("auth-code-1", state)

    assert status.state == "connected"
    assert status.granted_scopes == ("user.info.stats",)
    assert status.display_name is None  # profile fetch was not attempted
    assert len(transport.calls) == 1  # token exchange only, no user info call
    read_cap = _capability(context, "read_account")
    assert read_cap.is_supported is False
    assert read_cap.authorization_status == "pending"
    assert read_cap.verified_at is None
    assert ProviderService(context.database).is_capability_supported("read_account") is False
    assert _official_source(context).authorization_status == "pending"


# --------------------------------------------------------------- check/refresh
def test_check_connection_verifies_profile_without_unnecessary_refresh(context):
    service, transport, _store, clock = _service(context)
    _configure(service)
    _connect(service, transport)
    transport.calls.clear()
    clock.advance(minutes=10)
    transport.queue_json(_profile_payload(display_name="Alice Verified"))

    status = service.check_connection()

    assert len(transport.calls) == 1
    assert transport.calls[0].method == "GET" and "/v2/user/info/" in transport.calls[0].url
    assert status.state == "connected" and status.last_error is None
    assert status.display_name == "Alice Verified"
    assert status.verified_at == clock.now
    assert status.expires_at == NOW + timedelta(seconds=7200)  # unchanged


def test_check_connection_refreshes_expired_access_token_and_rotates_refresh(context):
    service, transport, store, clock = _service(context)
    _configure(service)
    _connect(service, transport)
    transport.calls.clear()
    clock.advance(hours=3)  # access token (2h) expired; refresh token still valid
    new_access = "act.refreshed-2"
    new_refresh = "rft.rotated-2"
    transport.queue_json(
        _token_payload(access_token=new_access, refresh_token=new_refresh, expires_in=7200)
    )
    transport.queue_json(_profile_payload(display_name="Alice Refreshed"))

    status = service.check_connection()

    assert [call.method for call in transport.calls] == ["POST", "GET"]
    refresh_call, profile_call = transport.calls
    assert refresh_call.url.endswith("/v2/oauth/token/")
    assert refresh_call.data["grant_type"] == "refresh_token"
    assert refresh_call.data["refresh_token"] == REFRESH
    assert profile_call.headers["Authorization"] == f"Bearer {new_access}"
    assert status.state == "connected" and status.last_error is None
    assert status.display_name == "Alice Refreshed"
    assert status.expires_at == clock.now + timedelta(seconds=7200)
    assert status.verified_at == clock.now

    parsed = json.loads(store.get_secret(SERVICE_NAME, "official_tiktok.session"))
    assert parsed["access_token"] == new_access
    assert parsed["refresh_token"] == new_refresh  # rotated token persisted
    assert parsed["refresh_expires_at"] == (clock.now + timedelta(seconds=15_552_000)).isoformat()
    assert ProviderService(context.database).is_capability_supported("read_account") is True


def test_check_connection_refreshes_on_401_invalid_token(context):
    service, transport, store, _clock = _service(context)
    _configure(service)
    _connect(service, transport)
    transport.calls.clear()
    transport.queue_json({"error": {"code": "access_token_invalid", "message": "invalid"}}, status=401)
    transport.queue_json(_token_payload(access_token="act.third", refresh_token="rft.third"))
    transport.queue_json(_profile_payload(display_name="Alice Third"))

    status = service.check_connection()

    assert [call.method for call in transport.calls] == ["GET", "POST", "GET"]
    assert transport.calls[1].data["grant_type"] == "refresh_token"
    assert transport.calls[2].headers["Authorization"] == "Bearer act.third"
    assert status.state == "connected" and status.last_error is None
    parsed = json.loads(store.get_secret(SERVICE_NAME, "official_tiktok.session"))
    assert parsed["access_token"] == "act.third" and parsed["refresh_token"] == "rft.third"


def test_check_connection_marks_session_expired_when_refresh_is_rejected(context):
    service, transport, store, clock = _service(context)
    _configure(service)
    _connect(service, transport)
    transport.calls.clear()
    clock.advance(hours=3)
    transport.queue_json({"error": "invalid_request", "error_description": "expired"}, status=400)

    status = service.check_connection()

    assert len(transport.calls) == 1  # refresh attempt failed, no profile call
    assert status.state == "expired" and status.connected is False
    assert status.last_error == "token_refresh_failed"
    parsed = json.loads(store.get_secret(SERVICE_NAME, "official_tiktok.session"))
    assert parsed["expires_at"] == clock.now.isoformat()
    assert parsed["refresh_expires_at"] == clock.now.isoformat()
    read_cap = _capability(context, "read_account")
    assert read_cap.is_supported is False and read_cap.authorization_status == "pending"
    assert ProviderService(context.database).is_capability_supported("read_account") is False
    assert _official_source(context).authorization_status == "pending"
    assert _official_source(context).last_error == "token_refresh_failed"


def test_check_connection_expired_refresh_token_makes_no_network_call(context):
    service, transport, _store, clock = _service(context)
    _configure(service)
    _connect(service, transport)
    transport.calls.clear()
    clock.advance(days=181)

    status = service.check_connection()

    assert transport.calls == []
    assert status.state == "expired" and status.last_error == "token_refresh_failed"
    assert ProviderService(context.database).is_capability_supported("read_account") is False


def test_check_connection_records_network_and_rate_limit_errors_without_losing_session(context):
    service, transport, _store, clock = _service(context)
    _configure(service)
    _connect(service, transport)
    transport.calls.clear()
    clock.advance(minutes=5)

    transport.queue(TransportError("network_error"))
    status = service.check_connection()
    assert status.state == "connected" and status.last_error == "network_error"
    assert status.verified_at == NOW  # unchanged by the failed check
    assert ProviderService(context.database).is_capability_supported("read_account") is True
    assert _official_source(context).last_error == "network_error"

    transport.queue(
        HttpResponse(
            status=429,
            body={"error": {"code": "rate_limit_exceeded", "message": "slow"}},
            headers={"Retry-After": "30"},
        )
    )
    status = service.check_connection()
    assert status.state == "connected" and status.last_error == "rate_limited"
    assert status.verified_at == NOW

    # A later successful check clears the error again.
    transport.queue_json(_profile_payload(display_name="Alice Recovered"))
    status = service.check_connection()
    assert status.last_error is None and status.display_name == "Alice Recovered"
    assert status.verified_at == clock.now
    assert _official_source(context).last_error is None


def test_check_connection_reports_not_configured_and_not_connected(context):
    service, _transport, _store, _clock = _service(context)
    status = service.check_connection()
    assert status.state == "not_configured" and status.last_error == "not_configured"

    _configure(service)
    status = service.check_connection()
    assert status.state == "not_connected" and status.last_error == "not_connected"


# ----------------------------------------------------------------- disconnect
def test_disconnect_revokes_token_and_clears_session_but_keeps_config(context):
    service, transport, store, _clock = _service(context)
    _configure(service)
    _connect(service, transport)
    transport.calls.clear()
    transport.queue(HttpResponse(status=200, body=None))

    result = service.disconnect()

    assert result.revoked is True and result.error_code is None
    assert result.status.state == "not_connected" and result.status.configured is True
    assert len(transport.calls) == 1
    revoke_call = transport.calls[0]
    assert revoke_call.method == "POST" and revoke_call.url.endswith("/v2/oauth/revoke/")
    assert revoke_call.data == {
        "client_key": CLIENT_KEY,
        "client_secret": SECRET,
        "token": ACCESS,
    }
    assert store.get_secret(SERVICE_NAME, "official_tiktok.session") is None
    assert store.get_secret(SERVICE_NAME, "official_tiktok.client_secret") == SECRET  # config kept
    read_cap = _capability(context, "read_account")
    assert read_cap.is_supported is False and read_cap.authorization_status == "pending"
    source = _official_source(context)
    assert source.authorization_status == "pending" and source.enabled is True

    # Without a session, disconnect is a harmless no-op that makes no network call.
    transport.calls.clear()
    result2 = service.disconnect()
    assert result2.revoked is False and result2.error_code is None
    assert transport.calls == []
    assert service.get_status().state == "not_connected"


def test_disconnect_clears_local_tokens_even_when_revoke_fails(context):
    service, transport, store, _clock = _service(context)
    _configure(service)
    _connect(service, transport)

    # TikTok rejects revocation.
    transport.queue_json({"error": "invalid_request", "error_description": "bad"}, status=400)
    result = service.disconnect()
    assert result.revoked is False and result.error_code == "revoke_failed"
    assert result.status.state == "not_connected"
    assert store.get_secret(SERVICE_NAME, "official_tiktok.session") is None
    assert ProviderService(context.database).is_capability_supported("read_account") is False

    # Network failure during revocation is still reported as a code only.
    _connect(service, transport)
    transport.queue(TransportError("network_error"))
    result = service.disconnect()
    assert result.revoked is False and result.error_code == "network_error"
    assert result.status.state == "not_connected"
    assert store.get_secret(SERVICE_NAME, "official_tiktok.session") is None
    assert SECRET not in (result.error_code or "")


# ------------------------------------------------------------ persistence
def test_session_survives_restart_and_reseeding_without_network(context):
    store = InMemoryCredentialStore()
    clock = Clock()
    transport = FakeTransport()
    service, transport, store, clock = _service(context, transport=transport, store=store, clock=clock)
    _configure(service)
    connected = _connect(service, transport)
    assert connected.state == "connected"

    # Simulate a restart: provider manifest seeding overwrites capabilities
    # with the static defaults; then a new ConnectorService syncs again.
    with context.database.session() as session:
        seed_defaults(session)
    assert _capability(context, "read_account").is_supported is False
    assert _official_source(context).authorization_status == "not_authorized"

    transport2 = FakeTransport()  # no queued responses: any request would fail the test
    credentials2 = CredentialManager(store)
    connector2 = OfficialTikTokConnector(transport2, clock=clock)
    service2 = ConnectorService(
        context.database,
        context.settings,
        context.providers,
        credentials2,
        connector=connector2,
        clock=clock,
    )

    status = service2.get_status()
    assert status.state == "connected"
    assert status.display_name == "Alice"
    assert transport2.calls == []  # restored from the credential store, no network
    read_cap = _capability(context, "read_account")
    assert read_cap.is_supported is True and read_cap.authorization_status == "authorized"
    assert read_cap.verified_at == NOW
    assert _official_source(context).authorization_status == "authorized"
    assert _official_source(context).last_checked_at == NOW
    assert ProviderService(context.database).is_capability_supported("read_account") is True
    assert ProviderService(context.database).is_operation_supported("follow") is False


def test_corrupted_session_is_discarded_and_reported(context):
    store = InMemoryCredentialStore()
    service, _transport, store, _clock = _service(context, store=store)
    _configure(service)
    store.set_secret(SERVICE_NAME, "official_tiktok.session", "not-valid-json")

    status = service.get_status()
    assert status.state == "not_connected"
    assert status.last_error == "session_invalid"
    assert store.get_secret(SERVICE_NAME, "official_tiktok.session") is None
    assert _capability(context, "read_account").is_supported is False
    assert _official_source(context).authorization_status == "pending"


def test_credential_store_failures_are_reported_safely(context):
    class BrokenStore:
        def get_secret(self, service, key):
            raise RuntimeError("vault down secret=super_secret_value_123")

        def set_secret(self, service, key, value):
            raise RuntimeError("vault down")

        def delete_secret(self, service, key):
            raise RuntimeError("vault down")

    store = BrokenStore()
    credentials = CredentialManager(store)
    connector = OfficialTikTokConnector(FakeTransport(), clock=Clock())
    service = ConnectorService(
        context.database,
        context.settings,
        context.providers,
        credentials,
        connector=connector,
        clock=Clock(),
    )
    status = service.get_status()
    assert status.state == "not_configured"
    assert status.last_error == "credential_store_error"
    assert "super_secret_value_123" not in repr(status)

    with pytest.raises(ConnectorError) as excinfo:
        service.save_config(
            client_key=CLIENT_KEY,
            client_secret=SECRET,
            redirect_uri=REDIRECT,
            scopes="user.info.basic",
        )
    assert excinfo.value.code == "credential_store_error"
    assert "super_secret_value_123" not in str(excinfo.value)


# ------------------------------------------------- safety: no execution hook
def test_connector_never_executes_follow_or_unfollow_even_if_capability_is_hacked(context):
    service, transport, _store, _clock = _service(context)
    _configure(service)
    _connect(service, transport)

    # Even if the follow row were manually flipped to authorized, the official
    # connector provides no executor for Follow/Unfollow.
    assert service.executor_for("follow") is None
    assert service.executor_for("unfollow") is None
    with context.database.session() as session:
        follow_cap = session.scalar(
            select(ProviderCapability).where(
                ProviderCapability.provider_name == "official_tiktok",
                ProviderCapability.capability_name == "follow",
            )
        )
        follow_cap.is_supported = True
        follow_cap.authorization_status = "authorized"

    account_id = _account(context)
    manager = OperationManager(
        context.database,
        settings=context.settings,
        providers=context.providers,
        executor_resolver=service.executor_for,
        clock=lambda: NOW,
    )
    operation = manager.add_follow(account_id)
    assert operation.status == "awaiting_authorized_provider"  # never succeeded, never executed
    assert manager.get_operation(operation.id).completed_at is None
    logs = context.operations.list_operation_logs(operation.id)
    assert [log.event_type for log in logs] == ["created", "transition"]
    assert logs[-1].new_status == "awaiting_authorized_provider"
    assert logs[-1].details == "no_executor_available"


def test_connector_capabilities_never_include_discovery(context):
    service, transport, _store, _clock = _service(context)
    _configure(service)
    _connect(service, transport)
    status = service.get_status()
    assert status.connected is True
    cap = _capability(context, "discover_accounts")
    assert cap.is_supported is False and cap.authorization_status == "not_authorized"
    provider = ProviderService(context.database)
    assert provider.is_capability_supported("discover_accounts") is False
    assert any("لا توفّر" in (cap.notes or "") for _ in [0])  # manifest note kept
