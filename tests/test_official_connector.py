"""Official TikTok connector network-layer tests (fake HTTP transport only)."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import pytest

from app.providers.base_provider import CapabilityNotSupportedError, SearchRequest
from app.providers.official_connector import (
    ALLOWED_SCOPES,
    AUTH_URL,
    REVOKE_URL,
    TOKEN_URL,
    USER_INFO_URL,
    AuthenticationError,
    ConnectorError,
    ConnectorNotConfiguredError,
    NetworkError,
    OAuthError,
    OAuthSession,
    OfficialConnectorConfig,
    OfficialTikTokConnector,
    OfficialTikTokProvider,
    RateLimitError,
    parse_scopes,
    validate_client_key,
    validate_client_secret,
    validate_redirect_uri,
)
from app.providers.transport import HttpResponse, TransportError

NOW = datetime(2026, 12, 21, 12, 0, 0)
CLIENT_KEY = "aw_client_key_123"
SECRET = "super_secret_value_123"
REDIRECT = "http://127.0.0.1:51234/callback"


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
                timeout=timeout,
            )
        )
        if not self.responses:
            raise AssertionError("Unexpected HTTP request in test")
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


def _config(**overrides) -> OfficialConnectorConfig:
    values = dict(
        client_key=CLIENT_KEY,
        client_secret=SECRET,
        redirect_uri=REDIRECT,
        scopes=("user.info.basic",),
    )
    values.update(overrides)
    return OfficialConnectorConfig(**values)


def _session(**overrides) -> OAuthSession:
    values = dict(
        access_token="act.token-value-1",
        refresh_token="rft.token-value-1",
        open_id="open-id-1",
        scope="user.info.basic",
        token_type="Bearer",
        expires_at=NOW + timedelta(hours=2),
        refresh_expires_at=NOW + timedelta(days=180),
        verified_at=NOW,
    )
    values.update(overrides)
    return OAuthSession(**values)


def _connector() -> tuple[OfficialTikTokConnector, FakeTransport]:
    transport = FakeTransport()
    return OfficialTikTokConnector(transport, clock=lambda: NOW), transport


def _token_payload(**overrides):
    payload = {
        "access_token": "act.new-token",
        "expires_in": 7200,
        "refresh_token": "rft.new-token",
        "refresh_expires_in": 15_552_000,
        "open_id": "open-id-1",
        "scope": "user.info.basic",
        "token_type": "Bearer",
    }
    payload.update(overrides)
    return payload


# ------------------------------------------------------------- validation
@pytest.mark.parametrize(
    "uri",
    [
        "http://localhost:8765/callback",
        "http://127.0.0.1:51234/callback",
        "http://localhost:3455/callback/",
        "http://127.0.0.1:1/x",
    ],
)
def test_validate_redirect_uri_accepts_loopback_http_with_explicit_port(uri):
    assert validate_redirect_uri(uri) == uri


@pytest.mark.parametrize(
    "uri",
    [
        None,
        "",
        "   ",
        "https://127.0.0.1:51234/callback",  # app listener is plain HTTP
        "http://example.com:51234/callback",
        "http://localhost/callback",  # explicit port required by TikTok desktop rules
        "http://localhost:51234/callback?x=1",
        "http://localhost:51234/callback#frag",
        "http://user:pass@localhost:51234/callback",
        "http://localhost:99999/callback",
        "http://localhost:51234",
        "ftp://localhost:51234/callback",
        "http://localhost:51234/callback with space",
        "http://localhost:51234/" + "a" * 520,
    ],
)
def test_validate_redirect_uri_rejects_invalid_values(uri):
    with pytest.raises(ConnectorError) as excinfo:
        validate_redirect_uri(uri)
    assert excinfo.value.code == "invalid_redirect_uri"


def test_scope_and_credential_validation():
    assert parse_scopes("user.info.basic") == ("user.info.basic",)
    assert parse_scopes("user.info.basic, user.info.stats") == ("user.info.basic", "user.info.stats")
    assert parse_scopes("user.info.profile user.info.basic user.info.basic") == (
        "user.info.profile",
        "user.info.basic",
    )
    assert ALLOWED_SCOPES == ("user.info.basic", "user.info.profile", "user.info.stats")
    for invalid in ("", "user.info.stats", "user.info.basic,follow.all", "user.info.basic admin"):
        with pytest.raises(ConnectorError) as excinfo:
            parse_scopes(invalid)
        assert excinfo.value.code == "invalid_scopes"

    assert validate_client_key(" aw_client_key_123 ") == CLIENT_KEY
    for invalid in ("", "ab", "has space", "ключ-key", "x" * 200, None):
        with pytest.raises(ConnectorError) as excinfo:
            validate_client_key(invalid)
        assert excinfo.value.code == "invalid_client_key"

    assert validate_client_secret(" super_secret_value_123 ") == SECRET
    for invalid in ("", "abc", "has space", None, "x" * 300):
        with pytest.raises(ConnectorError) as excinfo:
            validate_client_secret(invalid)
        assert excinfo.value.code == "invalid_client_secret"


def test_config_and_session_reprs_never_expose_tokens_or_secret():
    config = _config()
    assert SECRET not in repr(config)
    assert "client_secret" not in repr(config)  # hidden from repr
    assert config.is_complete is True

    session = _session(display_name="Alice", username="alice.fb")
    assert session.access_token not in repr(session)
    assert session.refresh_token not in repr(session)

    restored = OAuthSession.from_json(session.to_json())
    assert restored == session
    for key in ("access_token", "refresh_token"):
        assert key in json.loads(session.to_json())
    for bad in ("not json", "[]", '{"open_id":"x"}', '{"access_token":123}'):
        with pytest.raises(ConnectorError) as excinfo:
            OAuthSession.from_json(bad)
        assert excinfo.value.code == "session_invalid"


def test_session_expiry_helpers():
    session = _session()
    assert session.access_token_expired(NOW) is False
    assert session.access_token_expired(NOW + timedelta(hours=1, minutes=59)) is True  # 60s leeway
    assert session.refresh_token_expired(NOW + timedelta(days=179)) is False
    assert session.refresh_token_expired(NOW + timedelta(days=180)) is True
    assert _session(refresh_token=None).refresh_token_expired(NOW) is True
    assert _session(expires_at=None).access_token_expired(NOW) is True


# --------------------------------------------------------------- authorize
def test_start_authorization_builds_official_pkce_request_without_network():
    connector, transport = _connector()
    url, state = connector.start_authorization(_config(scopes=("user.info.basic", "user.info.stats")))

    parsed = urlparse(url)
    assert f"{parsed.scheme}://{parsed.netloc}{parsed.path}" == AUTH_URL
    params = {key: values[0] for key, values in parse_qs(parsed.query).items()}
    assert params["client_key"] == CLIENT_KEY
    assert params["response_type"] == "code"
    assert params["scope"] == "user.info.basic,user.info.stats"
    assert params["redirect_uri"] == REDIRECT
    assert params["state"] == state
    assert params["code_challenge_method"] == "S256"
    assert len(params["state"]) >= 32
    assert SECRET not in url  # the client secret never goes to the browser
    assert "client_secret" not in params

    pending = connector.pending
    assert pending is not None and pending.state == state
    assert 43 <= len(pending.code_verifier) <= 128
    assert re.fullmatch(r"[A-Za-z0-9\-._~]+", pending.code_verifier)
    # TikTok desktop guide: code_challenge = hex(SHA-256(code_verifier))
    expected_challenge = hashlib.sha256(pending.code_verifier.encode("ascii")).hexdigest()
    assert params["code_challenge"] == expected_challenge
    assert re.fullmatch(r"[0-9a-f]{64}", params["code_challenge"])
    assert transport.calls == []  # building the URL performs no I/O

    url2, state2 = connector.start_authorization(_config())
    assert state2 != state
    assert connector.pending.code_verifier != pending.code_verifier
    assert url2 != url


def test_start_authorization_requires_complete_config():
    connector, _transport = _connector()
    for config in (
        _config(client_key=""),
        _config(client_secret=None),
        _config(redirect_uri=""),
        _config(scopes=()),
    ):
        with pytest.raises(ConnectorNotConfiguredError) as excinfo:
            connector.start_authorization(config)
        assert excinfo.value.code == "not_configured"


# ---------------------------------------------------------- token exchange
def test_exchange_code_posts_documented_form_and_parses_tokens():
    connector, transport = _connector()
    config = _config(scopes=("user.info.basic", "user.info.stats"))
    _url, state = connector.start_authorization(config)
    verifier = connector.pending.code_verifier
    transport.queue_json(_token_payload(scope="user.info.basic,user.info.stats"))

    session = connector.exchange_code(config, "auth-code-1", state)

    assert len(transport.calls) == 1
    call = transport.calls[0]
    assert call.method == "POST" and call.url == TOKEN_URL
    assert call.headers["Content-Type"] == "application/x-www-form-urlencoded"
    assert call.data == {
        "client_key": CLIENT_KEY,
        "client_secret": SECRET,
        "code": "auth-code-1",
        "grant_type": "authorization_code",
        "redirect_uri": REDIRECT,
        "code_verifier": verifier,
    }
    assert call.json_body is None

    assert session.access_token == "act.new-token"
    assert session.refresh_token == "rft.new-token"
    assert session.open_id == "open-id-1"
    assert session.token_type == "Bearer"
    assert session.granted_scopes == ("user.info.basic", "user.info.stats")
    assert session.expires_at == NOW + timedelta(seconds=7200)
    assert session.refresh_expires_at == NOW + timedelta(seconds=15_552_000)
    assert connector.pending is None  # single-use flow state

    with pytest.raises(OAuthError) as excinfo:
        connector.exchange_code(config, "auth-code-1", state)
    assert excinfo.value.code == "oauth_flow_not_started"
    assert len(transport.calls) == 1


def test_exchange_code_rejects_state_mismatch_and_missing_code_without_network():
    connector, transport = _connector()
    config = _config()
    _url, state = connector.start_authorization(config)

    with pytest.raises(OAuthError) as excinfo:
        connector.exchange_code(config, "auth-code-1", "wrong-state")
    assert excinfo.value.code == "oauth_state_mismatch"
    assert transport.calls == []
    assert connector.pending is None
    with pytest.raises(OAuthError) as excinfo:
        connector.exchange_code(config, "auth-code-1", state)
    assert excinfo.value.code == "oauth_flow_not_started"

    _url, state = connector.start_authorization(config)
    with pytest.raises(OAuthError) as excinfo:
        connector.exchange_code(config, "   ", state)
    assert excinfo.value.code == "oauth_code_missing"
    assert transport.calls == []


@pytest.mark.parametrize(
    "response",
    [
        HttpResponse(status=400, body={"error": "invalid_request", "error_description": "bad"}),
        HttpResponse(status=200, body={"error": "invalid_request", "error_description": "bad"}),
        HttpResponse(status=200, body=None),
        HttpResponse(status=500, body="<html>server error</html>"),
    ],
)
def test_exchange_failures_are_generic_and_never_leak_secrets(response):
    connector, transport = _connector()
    config = _config()
    _url, state = connector.start_authorization(config)
    transport.queue(response)
    with pytest.raises(OAuthError) as excinfo:
        connector.exchange_code(config, "auth-code-secret-value", state)
    assert excinfo.value.code == "token_exchange_failed"
    message = str(excinfo.value)
    assert SECRET not in message
    assert "auth-code-secret-value" not in message
    assert "invalid_request" not in message


def test_exchange_maps_transport_failures_to_network_error():
    connector, transport = _connector()
    config = _config()
    _url, state = connector.start_authorization(config)
    transport.queue(TransportError("network_error"))
    with pytest.raises(NetworkError) as excinfo:
        connector.exchange_code(config, "auth-code-1", state)
    assert excinfo.value.code == "network_error"


def test_token_payload_without_refresh_token_tolerated():
    connector, transport = _connector()
    config = _config()
    _url, state = connector.start_authorization(config)
    payload = _token_payload()
    payload.pop("refresh_token")
    transport.queue_json(payload)
    session = connector.exchange_code(config, "auth-code-1", state)
    assert session.refresh_token is None
    assert session.refresh_expires_at is None


# --------------------------------------------------------- refresh / revoke
def test_refresh_uses_rotated_token_and_preserves_cached_profile():
    connector, transport = _connector()
    config = _config()
    previous = _session(display_name="Alice", username="alice.fb")
    transport.queue_json(
        _token_payload(
            access_token="act.second",
            refresh_token="rft.second",
            scope="user.info.basic,user.info.stats",
        )
    )

    refreshed = connector.refresh_tokens(config, previous)

    call = transport.calls[0]
    assert call.method == "POST" and call.url == TOKEN_URL
    assert call.data == {
        "client_key": CLIENT_KEY,
        "client_secret": SECRET,
        "grant_type": "refresh_token",
        "refresh_token": "rft.token-value-1",
    }
    assert refreshed.access_token == "act.second"
    assert refreshed.refresh_token == "rft.second"  # rotation replaces the old token
    assert refreshed.granted_scopes == ("user.info.basic", "user.info.stats")
    assert refreshed.expires_at == NOW + timedelta(seconds=7200)
    assert refreshed.display_name == "Alice" and refreshed.username == "alice.fb"
    assert refreshed.verified_at == NOW


def test_refresh_failure_uses_stable_code():
    connector, transport = _connector()
    config = _config()
    transport.queue_json({"error": "invalid_request", "error_description": "expired"}, status=400)
    with pytest.raises(OAuthError) as excinfo:
        connector.refresh_tokens(config, _session())
    assert excinfo.value.code == "token_refresh_failed"
    assert SECRET not in str(excinfo.value)
    assert "rft.token-value-1" not in str(excinfo.value)

    without_refresh = _session(refresh_token=None)
    with pytest.raises(OAuthError) as excinfo:
        connector.refresh_tokens(config, without_refresh)
    assert excinfo.value.code == "token_refresh_failed"
    assert len(transport.calls) == 1


def test_revoke_posts_access_token_and_handles_errors():
    connector, transport = _connector()
    config = _config()
    session = _session()
    transport.queue(HttpResponse(status=200, body=None))

    assert connector.revoke(config, session) is True
    call = transport.calls[0]
    assert call.method == "POST" and call.url == REVOKE_URL
    assert call.data == {
        "client_key": CLIENT_KEY,
        "client_secret": SECRET,
        "token": "act.token-value-1",
    }

    connector2, transport2 = _connector()
    transport2.queue_json({"error": "invalid_request", "error_description": "bad"}, status=400)
    with pytest.raises(OAuthError) as excinfo:
        connector2.revoke(config, session)
    assert excinfo.value.code == "revoke_failed"
    assert SECRET not in str(excinfo.value)


# -------------------------------------------------------------- own profile
def test_fetch_own_profile_basic_scope_requests_only_authorized_fields():
    connector, transport = _connector()
    session = _session(scope="user.info.basic")
    transport.queue_json(
        {
            "data": {
                "user": {
                    "open_id": "open-id-1",
                    "display_name": "Alice",
                    "avatar_url": "https://img.example/a.jpg",
                }
            },
            "error": {"code": "ok", "message": ""},
        }
    )

    profile = connector.fetch_own_profile(session)

    call = transport.calls[0]
    assert call.method == "GET"
    parsed = urlparse(call.url)
    assert f"{parsed.scheme}://{parsed.netloc}{parsed.path}" == USER_INFO_URL
    fields = parse_qs(parsed.query)["fields"][0].split(",")
    assert fields == ["open_id", "union_id", "avatar_url", "display_name"]
    assert "follower_count" not in fields and "username" not in fields
    assert call.headers["Authorization"] == "Bearer act.token-value-1"
    assert profile.open_id == "open-id-1"
    assert profile.display_name == "Alice"
    assert profile.avatar_url == "https://img.example/a.jpg"
    assert profile.username is None and profile.follower_count is None


def test_fetch_own_profile_all_scopes_parses_documented_fields():
    connector, transport = _connector()
    session = _session(scope="user.info.basic,user.info.profile,user.info.stats")
    transport.queue_json(
        {
            "data": {
                "user": {
                    "open_id": "open-id-1",
                    "union_id": "union-id-1",
                    "avatar_url": "https://img.example/a.jpg",
                    "display_name": "Alice",
                    "bio_description": "Hello",
                    "profile_deep_link": "snssdk1233://user/profile/open-id-1",
                    "is_verified": True,
                    "username": "alice.fb",
                    "follower_count": 1200,
                    "following_count": "300",
                    "likes_count": 50,
                    "video_count": 7,
                }
            },
            "error": {"code": "ok", "message": ""},
        }
    )

    profile = connector.fetch_own_profile(session)

    fields = parse_qs(urlparse(transport.calls[0].url).query)["fields"][0].split(",")
    assert set(fields) == {
        "open_id",
        "union_id",
        "avatar_url",
        "display_name",
        "bio_description",
        "profile_deep_link",
        "is_verified",
        "username",
        "follower_count",
        "following_count",
        "likes_count",
        "video_count",
    }
    assert profile.username == "alice.fb"
    assert profile.bio_description == "Hello"
    assert profile.is_verified is True
    assert profile.follower_count == 1200
    assert profile.following_count == 300
    assert profile.likes_count == 50 and profile.video_count == 7


def test_fetch_own_profile_requires_basic_scope_and_handles_api_errors():
    connector, transport = _connector()
    with pytest.raises(AuthenticationError) as excinfo:
        connector.fetch_own_profile(_session(scope="user.info.stats"))
    assert excinfo.value.code == "insufficient_scope"
    assert transport.calls == []

    # access_token_invalid (401) → authentication_expired
    transport.queue_json(
        {"error": {"code": "access_token_invalid", "message": "invalid", "log_id": "x"}},
        status=401,
    )
    with pytest.raises(AuthenticationError) as excinfo:
        connector.fetch_own_profile(_session())
    assert excinfo.value.code == "authentication_expired"
    assert "act.token-value-1" not in str(excinfo.value)

    # scope_not_authorized (401) → insufficient_scope
    transport.queue_json({"error": {"code": "scope_not_authorized", "message": "no"}}, status=401)
    with pytest.raises(AuthenticationError) as excinfo:
        connector.fetch_own_profile(_session())
    assert excinfo.value.code == "insufficient_scope"

    # 429 rate limit with Retry-After
    transport.queue(
        HttpResponse(
            status=429,
            body={"error": {"code": "rate_limit_exceeded", "message": "slow down"}},
            headers={"Retry-After": "45"},
        )
    )
    with pytest.raises(RateLimitError) as excinfo:
        connector.fetch_own_profile(_session())
    assert excinfo.value.code == "rate_limited" and excinfo.value.retry_after == 45

    # generic API error
    transport.queue_json({"error": {"code": "internal_error", "message": "boom"}}, status=500)
    with pytest.raises(ConnectorError) as excinfo:
        connector.fetch_own_profile(_session())
    assert excinfo.value.code == "api_error"
    assert "boom" not in str(excinfo.value)


def test_fetch_own_profile_supports_flat_data_and_transport_errors():
    connector, transport = _connector()
    transport.queue_json(
        {"data": {"open_id": "open-id-1", "display_name": "Flat User"}, "error": {"code": "ok"}}
    )
    profile = connector.fetch_own_profile(_session())
    assert profile.display_name == "Flat User"

    connector2, transport2 = _connector()
    transport2.queue(TransportError("network_error"))
    with pytest.raises(NetworkError) as excinfo:
        connector2.fetch_own_profile(_session())
    assert excinfo.value.code == "network_error"
    assert "act.token-value-1" not in str(excinfo.value)


# ---------------------------------------------------------- provider remains
def test_provider_manifest_never_declares_discovery_follow_or_unfollow():
    provider = OfficialTikTokProvider()
    assert provider.provider_name == "official_tiktok"
    assert provider.supports("discover_accounts") is False
    assert provider.supports("read_account") is False  # activated only by a verified OAuth session
    assert provider.supports("follow") is False
    assert provider.supports("unfollow") is False
    with pytest.raises(CapabilityNotSupportedError):
        provider.search(SearchRequest(keyword="Follow Back", language="en"))
