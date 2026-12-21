"""Official TikTok connector: Login Kit OAuth 2.0 (desktop) + Display API.

Only officially documented endpoints are implemented (verified against
developers.tiktok.com on 2026-12-21; see ``docs/OFFICIAL_TIKTOK_API.md``):

* Authorization page: ``https://www.tiktok.com/v2/auth/authorize/``
* Token / refresh:    ``https://open.tiktokapis.com/v2/oauth/token/``
* Revoke:             ``https://open.tiktokapis.com/v2/oauth/revoke/``
* Display API:        ``GET https://open.tiktokapis.com/v2/user/info/``
  (only the TikTok user who authorized the token)

Desktop OAuth requirements implemented here: PKCE (``S256``); TikTok's
desktop guide defines the challenge as the **hex encoding** of
``SHA-256(code_verifier)``. Redirect URIs must be loopback
(``localhost`` / ``127.0.0.1`` with an explicit port). Tokens are rotated on
refresh and must be persisted by the caller in the Windows Credential Manager.

**Not implemented, because TikTok's official APIs do not offer them:**
account discovery / search, reading arbitrary third-party accounts, Follow
and Unfollow. No browser automation or undocumented endpoint exists here, and
no request is sent unless the connector is configured and explicitly invoked.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import string
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlencode, urlparse

from app.constants import AuthorizationStatus, CapabilityName
from app.database.models import utcnow
from app.providers.base_provider import (
    BaseProvider,
    CapabilityNotSupportedError,
    ProviderCapabilitySpec,
    RawAccountRecord,
    SearchRequest,
)
from app.providers.transport import (
    HttpTransport,
    HttpResponse,
    TransportError,
    UrllibHttpTransport,
)

# --------------------------------------------------------------- endpoints
AUTH_URL = "https://www.tiktok.com/v2/auth/authorize/"
TOKEN_URL = "https://open.tiktokapis.com/v2/oauth/token/"
REVOKE_URL = "https://open.tiktokapis.com/v2/oauth/revoke/"
USER_INFO_URL = "https://open.tiktokapis.com/v2/user/info/"

#: Authorization scopes documented for Login Kit + Display API (own user only).
ALLOWED_SCOPES: tuple[str, ...] = (
    "user.info.basic",
    "user.info.profile",
    "user.info.stats",
)
REQUIRED_READ_SCOPE = "user.info.basic"
DEFAULT_SCOPES: tuple[str, ...] = ("user.info.basic",)

CAPABILITY_FIELDS: dict[str, tuple[str, ...]] = {
    "user.info.basic": ("open_id", "union_id", "avatar_url", "display_name"),
    "user.info.profile": ("bio_description", "profile_deep_link", "is_verified", "username"),
    "user.info.stats": ("follower_count", "following_count", "likes_count", "video_count"),
}

TOKEN_EXPIRY_LEEWAY_SECONDS = 60
_VERIFIER_ALPHABET = string.ascii_letters + string.digits + "-._~"
_VERIFIER_LENGTH = 64
_CLIENT_KEY_RE = re.compile(r"^[A-Za-z0-9._-]{4,128}$")
_CLIENT_SECRET_RE = re.compile(r"^[\x21-\x7E]{4,256}$")


# ------------------------------------------------------------------ errors
class ConnectorError(Exception):
    """Base connector error carrying a stable, localisable ``code``.

    Error messages never contain tokens, client secrets or raw response
    bodies; only the stable code is exposed.
    """

    def __init__(self, code: str, message: str | None = None, *, retry_after: int | None = None) -> None:
        self.code = code
        self.retry_after = retry_after
        super().__init__(message or code)

    def __str__(self) -> str:  # pragma: no cover - defensive, code only
        return self.code


class ConnectorNotConfiguredError(ConnectorError):
    """Client key / secret / redirect URI / scopes are missing or invalid."""


class OAuthError(ConnectorError):
    """OAuth flow failure (state mismatch, token exchange/refresh/revoke)."""


class AuthenticationError(ConnectorError):
    """Access token invalid/expired or required scope not granted."""


class RateLimitError(ConnectorError):
    """HTTP 429 from TikTok."""


class NetworkError(ConnectorError):
    """Transport-level failure."""


# ------------------------------------------------------- validation helpers
def validate_redirect_uri(value: str | None) -> str:
    """Validate a desktop (loopback) redirect URI per TikTok's rules.

    TikTok's desktop requirements: absolute ``http`` URI, host ``localhost`` or
    ``127.0.0.1``, explicit port, no query/fragment, fewer than 512 characters.
    This app's local callback listener serves plain HTTP, so ``https`` loopback
    URIs are rejected as unsupported.
    """
    text = (value or "").strip()
    if not text or len(text) > 512 or any(ch.isspace() for ch in text):
        raise ConnectorError("invalid_redirect_uri")
    try:
        parsed = urlparse(text)
        port = parsed.port
    except ValueError as exc:
        raise ConnectorError("invalid_redirect_uri") from exc
    if parsed.scheme != "http":
        raise ConnectorError("invalid_redirect_uri")
    if parsed.hostname not in ("localhost", "127.0.0.1"):
        raise ConnectorError("invalid_redirect_uri")
    if port is None or not (1 <= port <= 65535):
        raise ConnectorError("invalid_redirect_uri")
    if parsed.username or parsed.password or parsed.query or parsed.fragment or parsed.params:
        raise ConnectorError("invalid_redirect_uri")
    if not parsed.path.startswith("/"):
        raise ConnectorError("invalid_redirect_uri")
    return text


def parse_scopes(value: str | tuple[str, ...] | list[str] | None) -> tuple[str, ...]:
    """Validate comma/space separated official scopes; ``user.info.basic`` is required."""
    if value is None:
        raise ConnectorError("invalid_scopes")
    if isinstance(value, str):
        parts = [part for part in re.split(r"[,\s]+", value.strip()) if part]
    else:
        parts = [str(part).strip() for part in value if str(part).strip()]
    scopes: list[str] = []
    for part in parts:
        if part not in ALLOWED_SCOPES:
            raise ConnectorError("invalid_scopes")
        if part not in scopes:
            scopes.append(part)
    if REQUIRED_READ_SCOPE not in scopes:
        raise ConnectorError("invalid_scopes")
    return tuple(scopes)


def validate_client_key(value: str | None) -> str:
    text = (value or "").strip()
    if not _CLIENT_KEY_RE.match(text):
        raise ConnectorError("invalid_client_key")
    return text


def validate_client_secret(value: str | None) -> str:
    text = value.strip() if isinstance(value, str) else ""
    if not _CLIENT_SECRET_RE.match(text):
        raise ConnectorError("invalid_client_secret")
    return text


# -------------------------------------------------------------- data types
@dataclass(frozen=True)
class OfficialConnectorConfig:
    client_key: str
    redirect_uri: str
    scopes: tuple[str, ...]
    client_secret: str | None = field(default=None, repr=False)

    @property
    def is_complete(self) -> bool:
        return bool(self.client_key and self.client_secret and self.redirect_uri and self.scopes)


@dataclass(frozen=True)
class PendingAuth:
    state: str
    code_verifier: str = field(repr=False)


def _parse_iso(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is not None:
        return parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


@dataclass(frozen=True)
class OAuthSession:
    """Persisted OAuth session. ``repr`` hides tokens."""

    access_token: str = field(repr=False)
    refresh_token: str | None = field(default=None, repr=False)
    open_id: str = ""
    scope: str = ""
    token_type: str = "Bearer"
    expires_at: datetime | None = None
    refresh_expires_at: datetime | None = None
    verified_at: datetime | None = None
    display_name: str | None = None
    username: str | None = None

    @property
    def granted_scopes(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(part for part in re.split(r"[,\s]+", self.scope or "") if part))

    def access_token_expired(self, now: datetime, leeway_seconds: int = TOKEN_EXPIRY_LEEWAY_SECONDS) -> bool:
        if self.expires_at is None:
            return True
        return now >= self.expires_at - timedelta(seconds=leeway_seconds)

    def refresh_token_expired(self, now: datetime) -> bool:
        if not self.refresh_token or self.refresh_expires_at is None:
            return True
        return now >= self.refresh_expires_at

    def to_json(self) -> str:
        return json.dumps(
            {
                "access_token": self.access_token,
                "refresh_token": self.refresh_token,
                "open_id": self.open_id,
                "scope": self.scope,
                "token_type": self.token_type,
                "expires_at": _iso(self.expires_at),
                "refresh_expires_at": _iso(self.refresh_expires_at),
                "verified_at": _iso(self.verified_at),
                "display_name": self.display_name,
                "username": self.username,
            },
            ensure_ascii=False,
        )

    @classmethod
    def from_json(cls, raw: str) -> "OAuthSession":
        try:
            data = json.loads(raw)
        except (TypeError, json.JSONDecodeError) as exc:
            raise ConnectorError("session_invalid") from exc
        if not isinstance(data, dict):
            raise ConnectorError("session_invalid")
        access_token = data.get("access_token")
        if not isinstance(access_token, str) or not access_token:
            raise ConnectorError("session_invalid")
        refresh_token = data.get("refresh_token")
        if refresh_token is not None and not isinstance(refresh_token, str):
            raise ConnectorError("session_invalid")
        return cls(
            access_token=access_token,
            refresh_token=refresh_token or None,
            open_id=str(data.get("open_id") or ""),
            scope=str(data.get("scope") or ""),
            token_type=str(data.get("token_type") or "Bearer"),
            expires_at=_parse_iso(data.get("expires_at")),
            refresh_expires_at=_parse_iso(data.get("refresh_expires_at")),
            verified_at=_parse_iso(data.get("verified_at")),
            display_name=data.get("display_name") if isinstance(data.get("display_name"), str) else None,
            username=data.get("username") if isinstance(data.get("username"), str) else None,
        )


@dataclass(frozen=True)
class OwnProfile:
    """Profile of the TikTok user who authorized the app (Display API)."""

    open_id: str
    display_name: str | None = None
    username: str | None = None
    avatar_url: str | None = None
    bio_description: str | None = None
    is_verified: bool | None = None
    follower_count: int | None = None
    following_count: int | None = None
    likes_count: int | None = None
    video_count: int | None = None


# ----------------------------------------------------------------- helpers
def _optional_str(value: Any) -> str | None:
    if isinstance(value, str):
        text = value.strip()
        return text or None
    return None


def _optional_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None


def _parse_retry_after(value: str | None) -> int | None:
    if value is None:
        return None
    text = value.strip()
    if text.isdigit():
        return max(0, min(int(text), 86_400))
    return None


def _generate_code_verifier() -> str:
    return "".join(secrets.choice(_VERIFIER_ALPHABET) for _ in range(_VERIFIER_LENGTH))


def _code_challenge(verifier: str) -> str:
    """TikTok desktop PKCE: hex encoding of SHA-256(code_verifier)."""
    return hashlib.sha256(verifier.encode("ascii")).hexdigest()


def _api_error_name(body: Any) -> str:
    if not isinstance(body, dict):
        return ""
    error = body.get("error")
    if isinstance(error, dict):
        code = error.get("code")
        if isinstance(code, str) and code and code != "ok":
            return code
        return ""
    if isinstance(error, str):
        return error
    return ""


# --------------------------------------------------------------- connector
class OfficialTikTokConnector:
    """Network layer for the official TikTok Login Kit + Display API."""

    def __init__(self, transport: HttpTransport | None = None, *, clock=utcnow) -> None:
        self._transport: HttpTransport = transport or UrllibHttpTransport()
        self._clock = clock
        self._pending: PendingAuth | None = None

    # ------------------------------------------------------------- plumbing
    @property
    def pending(self) -> PendingAuth | None:
        return self._pending

    def set_transport(self, transport: HttpTransport) -> None:
        self._transport = transport

    def cancel_pending(self) -> None:
        self._pending = None

    def _request(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        data: dict[str, str] | None = None,
    ) -> HttpResponse:
        try:
            return self._transport.request(method, url, headers=headers, data=data, timeout=15.0)
        except TransportError as exc:
            raise NetworkError("network_error") from exc
        except Exception as exc:  # defensive: never leak request contents
            raise NetworkError("network_error") from exc

    # ------------------------------------------------------------ authorize
    def start_authorization(self, config: OfficialConnectorConfig) -> tuple[str, str]:
        """Create state + PKCE verifier and return ``(authorization_url, state)``."""
        if not config.is_complete:
            raise ConnectorNotConfiguredError("not_configured")
        state = secrets.token_urlsafe(32)
        code_verifier = _generate_code_verifier()
        self._pending = PendingAuth(state=state, code_verifier=code_verifier)
        params = {
            "client_key": config.client_key,
            "response_type": "code",
            "scope": ",".join(config.scopes),
            "redirect_uri": config.redirect_uri,
            "state": state,
            "code_challenge": _code_challenge(code_verifier),
            "code_challenge_method": "S256",
        }
        return f"{AUTH_URL}?{urlencode(params)}", state

    # --------------------------------------------------------------- tokens
    def _parse_token_response(self, response: HttpResponse, error_code: str) -> dict[str, Any]:
        body = response.body
        if response.status < 400 and isinstance(body, dict) and body.get("access_token"):
            return body
        raise OAuthError(error_code)

    def _session_from_payload(
        self,
        data: dict[str, Any],
        now: datetime,
        error_code: str,
        previous: OAuthSession | None = None,
    ) -> OAuthSession:
        try:
            expires_in = int(data.get("expires_in") or 0)
            refresh_expires_in = int(data.get("refresh_expires_in") or 0)
        except (TypeError, ValueError) as exc:
            raise OAuthError(error_code) from exc
        access_token = data.get("access_token")
        if not isinstance(access_token, str) or not access_token:
            raise OAuthError(error_code)
        refresh_token = data.get("refresh_token")
        if not isinstance(refresh_token, str) or not refresh_token:
            refresh_token = previous.refresh_token if previous is not None else None
        open_id = str(data.get("open_id") or (previous.open_id if previous is not None else ""))
        scope = str(data.get("scope") or (previous.scope if previous is not None else ""))
        token_type = str(data.get("token_type") or "Bearer")
        expires_at = now + timedelta(seconds=max(0, expires_in)) if expires_in > 0 else None
        refresh_expires_at = (
            now + timedelta(seconds=max(0, refresh_expires_in))
            if refresh_token and refresh_expires_in > 0
            else (previous.refresh_expires_at if refresh_token and previous is not None else None)
        )
        return OAuthSession(
            access_token=access_token,
            refresh_token=refresh_token,
            open_id=open_id,
            scope=scope,
            token_type=token_type,
            expires_at=expires_at,
            refresh_expires_at=refresh_expires_at,
            verified_at=previous.verified_at if previous is not None else None,
            display_name=previous.display_name if previous is not None else None,
            username=previous.username if previous is not None else None,
        )

    def exchange_code(self, config: OfficialConnectorConfig, code: str, state: str) -> OAuthSession:
        """Validate the callback state and exchange the authorization code."""
        if not config.is_complete:
            raise ConnectorNotConfiguredError("not_configured")
        pending = self._pending
        self._pending = None  # single-use, also cleared on failure
        if pending is None:
            raise OAuthError("oauth_flow_not_started")
        if not isinstance(state, str) or not hmac.compare_digest(state, pending.state):
            raise OAuthError("oauth_state_mismatch")
        if not isinstance(code, str) or not code.strip():
            raise OAuthError("oauth_code_missing")
        response = self._request(
            "POST",
            TOKEN_URL,
            headers={"Content-Type": "application/x-www-form-urlencoded", "Cache-Control": "no-cache"},
            data={
                "client_key": config.client_key,
                "client_secret": config.client_secret or "",
                "code": code.strip(),
                "grant_type": "authorization_code",
                "redirect_uri": config.redirect_uri,
                "code_verifier": pending.code_verifier,
            },
        )
        payload = self._parse_token_response(response, "token_exchange_failed")
        now = self._clock()
        return self._session_from_payload(payload, now, "token_exchange_failed")

    def refresh_tokens(self, config: OfficialConnectorConfig, session: OAuthSession) -> OAuthSession:
        """Refresh the access token; TikTok rotates the refresh token on every refresh."""
        if not config.is_complete:
            raise ConnectorNotConfiguredError("not_configured")
        if not session.refresh_token:
            raise OAuthError("token_refresh_failed")
        response = self._request(
            "POST",
            TOKEN_URL,
            headers={"Content-Type": "application/x-www-form-urlencoded", "Cache-Control": "no-cache"},
            data={
                "client_key": config.client_key,
                "client_secret": config.client_secret or "",
                "grant_type": "refresh_token",
                "refresh_token": session.refresh_token,
            },
        )
        payload = self._parse_token_response(response, "token_refresh_failed")
        now = self._clock()
        return self._session_from_payload(payload, now, "token_refresh_failed", previous=session)

    def revoke(self, config: OfficialConnectorConfig, session: OAuthSession) -> bool:
        """Revoke the user access token at TikTok. Raises ``OAuthError`` on failure."""
        if not config.is_complete:
            raise ConnectorNotConfiguredError("not_configured")
        if not session.access_token:
            raise OAuthError("revoke_failed")
        response = self._request(
            "POST",
            REVOKE_URL,
            headers={"Content-Type": "application/x-www-form-urlencoded", "Cache-Control": "no-cache"},
            data={
                "client_key": config.client_key,
                "client_secret": config.client_secret or "",
                "token": session.access_token,
            },
        )
        body = response.body
        failed = response.status >= 400 or (
            isinstance(body, dict) and bool(body.get("error") or body.get("error_description"))
        )
        if failed:
            raise OAuthError("revoke_failed")
        return True

    # ----------------------------------------------------------- own profile
    def fetch_own_profile(self, session: OAuthSession) -> OwnProfile:
        """Read the authorized user's own profile via the Display API."""
        scopes = set(session.granted_scopes)
        if REQUIRED_READ_SCOPE not in scopes or not session.access_token:
            raise AuthenticationError("insufficient_scope")
        fields: list[str] = []
        for scope in ALLOWED_SCOPES:
            if scope in scopes:
                fields.extend(CAPABILITY_FIELDS[scope])
        request_url = f"{USER_INFO_URL}?{urlencode({'fields': ','.join(dict.fromkeys(fields))})}"
        response = self._request(
            "GET",
            request_url,
            headers={"Authorization": f"Bearer {session.access_token}"},
        )
        body = response.body
        error_name = _api_error_name(body)

        if response.status == 429 or error_name == "rate_limit_exceeded":
            raise RateLimitError(
                "rate_limited", retry_after=_parse_retry_after(response.header("Retry-After"))
            )
        if error_name in ("scope_not_authorized", "scope_permission_missed"):
            raise AuthenticationError("insufficient_scope")
        if error_name == "access_token_invalid":
            raise AuthenticationError("authentication_expired")
        if response.status == 401:
            raise AuthenticationError("authentication_expired")
        if response.status >= 400 or (error_name and error_name != "ok"):
            raise ConnectorError("api_error")
        if not isinstance(body, dict):
            raise ConnectorError("api_error")

        data = body.get("data")
        user: Any = None
        if isinstance(data, dict):
            candidate = data.get("user")
            user = candidate if isinstance(candidate, dict) else data
        if not isinstance(user, dict):
            raise ConnectorError("api_error")
        open_id = _optional_str(user.get("open_id")) or session.open_id
        if not open_id:
            raise ConnectorError("api_error")
        is_verified = user.get("is_verified") if isinstance(user.get("is_verified"), bool) else None
        return OwnProfile(
            open_id=open_id,
            display_name=_optional_str(user.get("display_name")),
            username=_optional_str(user.get("username")),
            avatar_url=_optional_str(user.get("avatar_url")),
            bio_description=_optional_str(user.get("bio_description")),
            is_verified=is_verified,
            follower_count=_optional_int(user.get("follower_count")),
            following_count=_optional_int(user.get("following_count")),
            likes_count=_optional_int(user.get("likes_count")),
            video_count=_optional_int(user.get("video_count")),
        )


# ------------------------------------------------------ declarative provider
class OfficialTikTokProvider(BaseProvider):
    """Declarative capability manifest for the official connector.

    Seeding registers this manifest; :class:`~app.services.connector_service.ConnectorService`
    then syncs the *effective* state: ``read_account`` becomes supported only
    when a verified OAuth session grants ``user.info.basic`` (and only for the
    authorized user's own profile). ``discover_accounts``, ``follow`` and
    ``unfollow`` are never supported because TikTok's official APIs provide no
    endpoint/scope for them.
    """

    provider_name = "official_tiktok"
    source_type = "official_api"
    authorization_status = AuthorizationStatus.NOT_AUTHORIZED.value

    _CAPABILITIES: tuple[ProviderCapabilitySpec, ...] = (
        ProviderCapabilitySpec(
            capability_name=CapabilityName.DISCOVER_ACCOUNTS.value,
            is_supported=False,
            authorization_status=AuthorizationStatus.NOT_AUTHORIZED.value,
            notes=(
                "واجهات TikTok الرسمية (Login Kit / Display API) لا توفّر بحثاً عاماً أو اكتشافاً للحسابات؛ "
                "هذه القدرة غير مدعومة."
            ),
        ),
        ProviderCapabilitySpec(
            capability_name=CapabilityName.READ_ACCOUNT.value,
            is_supported=False,
            authorization_status=AuthorizationStatus.NOT_AUTHORIZED.value,
            notes=(
                "يوفّر الموصل الرسمي قراءة الملف الشخصي للمستخدم المصرح به فقط عبر Login Kit + Display API "
                "عند إعداد Client Key/Secret وإكمال OAuth ومنح user.info.basic؛ لا يقرأ حسابات أخرى."
            ),
        ),
        ProviderCapabilitySpec(
            capability_name=CapabilityName.FOLLOW.value,
            is_supported=False,
            authorization_status=AuthorizationStatus.NOT_AUTHORIZED.value,
            notes=(
                "لا توفّر واجهات TikTok الرسمية صلاحية أو نقطة نهاية لتنفيذ المتابعة؛ العملية تبقى Unsupported."
            ),
        ),
        ProviderCapabilitySpec(
            capability_name=CapabilityName.UNFOLLOW.value,
            is_supported=False,
            authorization_status=AuthorizationStatus.NOT_AUTHORIZED.value,
            notes=(
                "لا توفّر واجهات TikTok الرسمية صلاحية أو نقطة نهاية لإلغاء المتابعة؛ العملية تبقى Unsupported."
            ),
        ),
    )

    def capabilities(self) -> tuple[ProviderCapabilitySpec, ...]:
        return self._CAPABILITIES

    def search(self, request: SearchRequest) -> list[RawAccountRecord]:
        """Discovery is not offered by TikTok's official APIs."""
        raise CapabilityNotSupportedError(
            "official_tiktok: official APIs provide no account discovery endpoint"
        )


__all__ = [
    "ALLOWED_SCOPES",
    "AUTH_URL",
    "AuthenticationError",
    "CAPABILITY_FIELDS",
    "ConnectorError",
    "ConnectorNotConfiguredError",
    "DEFAULT_SCOPES",
    "NetworkError",
    "OAuthError",
    "OAuthSession",
    "OfficialConnectorConfig",
    "OfficialTikTokConnector",
    "OfficialTikTokProvider",
    "OwnProfile",
    "REQUIRED_READ_SCOPE",
    "REVOKE_URL",
    "RateLimitError",
    "TOKEN_URL",
    "USER_INFO_URL",
    "parse_scopes",
    "validate_client_key",
    "validate_client_secret",
    "validate_redirect_uri",
]
