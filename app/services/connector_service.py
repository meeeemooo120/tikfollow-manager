"""Coordinates the official TikTok connector, credentials and capabilities.

Responsibilities:

* Read/write connector configuration: Client Key, Redirect URI and scopes in
  ``app_settings``; the Client Secret and OAuth session in Windows Credential
  Manager (never in plain settings, never logged).
* Run the OAuth flow helpers (authorization URL, code exchange, refresh,
  revoke) and expose a safe :class:`ConnectorStatus`.
* Sync the *effective* capability rows of ``official_tiktok``:
  - ``discover_accounts``, ``follow``, ``unfollow``: always unsupported.
  - ``read_account``: supported + authorized only while a verified OAuth
    session grants ``user.info.basic`` — and it only ever reads the
    authorized user's own profile via the Display API.
* Provide :meth:`executor_for` to the Operation Manager. It always returns
  ``None`` because TikTok's official APIs have no Follow/Unfollow endpoint or
  scope; the Operation Manager keeps those operations ``Unsupported``.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select

from app.constants import (
    DEFAULT_OFFICIAL_REDIRECT_URI,
    DEFAULT_OFFICIAL_SCOPES,
    AuthorizationStatus,
    CapabilityName,
    SettingKey,
)
from app.database.database import Database
from app.database.models import DataSource, ProviderCapability, utcnow
from app.providers.official_connector import (
    ALLOWED_SCOPES,
    DEFAULT_SCOPES,
    REQUIRED_READ_SCOPE,
    AuthenticationError,
    ConnectorError,
    ConnectorNotConfiguredError,
    OAuthError,
    OAuthSession,
    OfficialConnectorConfig,
    OfficialTikTokConnector,
    OfficialTikTokProvider,
    parse_scopes,
    validate_client_key,
    validate_client_secret,
    validate_redirect_uri,
)
from app.providers.transport import HttpTransport
from app.security.credential_manager import CredentialError, CredentialManager
from app.services.provider_service import OFFICIAL_PROVIDER_NAME, ProviderService
from app.services.settings_service import SettingsService

logger = logging.getLogger(__name__)

_SCOPE_SPLIT_RE = re.compile(r"[,\s]+")

READ_ACCOUNT_AUTHORIZED_NOTE = (
    "قراءة الملف الشخصي للمستخدم المصرح به فقط عبر TikTok Login Kit + Display API "
    "(user.info.basic). لا يقرأ الموصل حسابات أخرى."
)
READ_ACCOUNT_UNAVAILABLE_NOTE = (
    "يتطلب إعداد Client Key/Secret وإكمال OAuth ومنح صلاحية user.info.basic؛ "
    "يقرأ الملف الشخصي للمستخدم المصرح به فقط."
)


@dataclass(frozen=True)
class ConnectorStatus:
    """Safe snapshot of the connector state (never contains secrets)."""

    state: str  # not_configured | not_connected | connected | expired
    configured: bool
    has_client_secret: bool
    client_key: str
    redirect_uri: str
    scopes: tuple[str, ...]
    connected: bool
    open_id: str | None = None
    display_name: str | None = None
    username: str | None = None
    granted_scopes: tuple[str, ...] = ()
    expires_at: datetime | None = None
    refresh_expires_at: datetime | None = None
    verified_at: datetime | None = None
    last_error: str | None = None

    def __repr__(self) -> str:  # pragma: no cover - safe repr, no tokens exist here
        return (
            f"ConnectorStatus(state={self.state!r}, configured={self.configured}, "
            f"connected={self.connected}, last_error={self.last_error!r})"
        )


@dataclass(frozen=True)
class DisconnectResult:
    revoked: bool
    error_code: str | None
    status: ConnectorStatus


class ConnectorService:
    def __init__(
        self,
        database: Database,
        settings: SettingsService,
        providers: ProviderService,
        credential_manager: CredentialManager,
        *,
        connector: OfficialTikTokConnector | None = None,
        transport: HttpTransport | None = None,
        clock=utcnow,
    ) -> None:
        self._db = database
        self._settings = settings
        self._providers = providers
        self._credentials = credential_manager
        self._clock = clock
        self._connector = connector or OfficialTikTokConnector(transport=transport, clock=clock)
        self._last_error: str | None = None
        self.sync_capabilities()

    # -------------------------------------------------------------- helpers
    def set_http_transport(self, transport: HttpTransport) -> None:
        """Replace the HTTP transport (used by tests; production uses urllib)."""
        self._connector.set_transport(transport)

    @property
    def credentials(self) -> CredentialManager:
        return self._credentials

    @property
    def http_connector(self) -> OfficialTikTokConnector:
        return self._connector

    def _raw_client_key(self) -> str:
        return (self._settings.get(SettingKey.OFFICIAL_CLIENT_KEY.value, "") or "").strip()

    def _raw_redirect_uri(self) -> str:
        value = self._settings.get(SettingKey.OFFICIAL_REDIRECT_URI.value, DEFAULT_OFFICIAL_REDIRECT_URI)
        return (value or DEFAULT_OFFICIAL_REDIRECT_URI).strip()

    def _raw_scopes(self) -> str:
        value = self._settings.get(SettingKey.OFFICIAL_SCOPES.value, DEFAULT_OFFICIAL_SCOPES)
        return value or DEFAULT_OFFICIAL_SCOPES

    def _read_secret(self) -> tuple[str | None, str | None]:
        """Return ``(secret, error_code)`` without leaking the secret."""
        try:
            return self._credentials.get_client_secret(), None
        except CredentialError:
            return None, "credential_store_error"

    def _config_or_none(self) -> tuple[OfficialConnectorConfig | None, str | None]:
        client_key = self._raw_client_key()
        secret, secret_error = self._read_secret()
        if secret_error is not None:
            return None, secret_error
        if not client_key or not secret:
            return None, None
        try:
            redirect_uri = validate_redirect_uri(self._raw_redirect_uri())
            scopes = parse_scopes(self._raw_scopes())
        except ConnectorError as exc:
            return None, exc.code
        return (
            OfficialConnectorConfig(
                client_key=client_key,
                client_secret=secret,
                redirect_uri=redirect_uri,
                scopes=scopes,
            ),
            None,
        )

    def _load_session(self) -> tuple[OAuthSession | None, str | None]:
        try:
            raw = self._credentials.get_session_json()
        except CredentialError:
            return None, "credential_store_error"
        if not raw:
            return None, None
        try:
            return OAuthSession.from_json(raw), None
        except ConnectorError:
            # Corrupted / tampered payload: remove it instead of trusting it.
            try:
                self._credentials.clear_session()
            except CredentialError:
                pass
            return None, "session_invalid"

    # ---------------------------------------------------------------- status
    def get_status(self) -> ConnectorStatus:
        """Return the current state without any network access."""
        client_key = self._raw_client_key()
        secret, secret_error = self._read_secret()
        scopes_display = tuple(part for part in _SCOPE_SPLIT_RE.split(self._raw_scopes()) if part) or DEFAULT_SCOPES
        redirect_display = self._raw_redirect_uri() or DEFAULT_OFFICIAL_REDIRECT_URI
        config, config_error = self._config_or_none()
        error = self._last_error or config_error or secret_error
        base = dict(
            configured=config is not None,
            has_client_secret=bool(secret),
            client_key=client_key,
            redirect_uri=redirect_display,
            scopes=scopes_display,
        )
        if config is None:
            return ConnectorStatus(state="not_configured", connected=False, last_error=error, **base)

        session, session_error = self._load_session()
        if session_error and self._last_error is None:
            error = session_error
        if session is None:
            return ConnectorStatus(state="not_connected", connected=False, last_error=error, **base)

        now = self._clock()
        if session.access_token_expired(now) and session.refresh_token_expired(now):
            state = "expired"
        else:
            state = "connected"
        return ConnectorStatus(
            state=state,
            connected=state == "connected",
            open_id=session.open_id or None,
            display_name=session.display_name,
            username=session.username,
            granted_scopes=session.granted_scopes,
            expires_at=session.expires_at,
            refresh_expires_at=session.refresh_expires_at,
            verified_at=session.verified_at,
            last_error=error,
            **base,
        )

    # ----------------------------------------------------------- config/save
    def save_config(
        self,
        *,
        client_key: str,
        redirect_uri: str,
        scopes: str | tuple[str, ...] | list[str],
        client_secret: str | None = None,
    ) -> OfficialConnectorConfig:
        """Validate and persist the connector configuration.

        ``client_secret=None`` (or blank) keeps the secret already stored in
        the credential manager. Secrets are never written to ``app_settings``.
        """
        key = validate_client_key(client_key)
        redirect = validate_redirect_uri(redirect_uri)
        scope_tuple = parse_scopes(scopes)

        existing_secret, secret_error = self._read_secret()
        if secret_error is not None:
            raise ConnectorError(secret_error)
        new_secret: str | None = None
        if isinstance(client_secret, str) and client_secret.strip():
            new_secret = validate_client_secret(client_secret)
        if new_secret is None and not existing_secret:
            raise ConnectorError("invalid_client_secret")

        if new_secret is not None:
            try:
                self._credentials.save_client_secret(new_secret)
            except CredentialError as exc:
                raise ConnectorError("credential_store_error") from exc

        self._settings.set(SettingKey.OFFICIAL_CLIENT_KEY.value, key)
        self._settings.set(SettingKey.OFFICIAL_REDIRECT_URI.value, redirect)
        self._settings.set(SettingKey.OFFICIAL_SCOPES.value, ",".join(scope_tuple))
        self._last_error = None
        self.sync_capabilities()
        return OfficialConnectorConfig(
            client_key=key,
            client_secret=new_secret or existing_secret,
            redirect_uri=redirect,
            scopes=scope_tuple,
        )

    # ----------------------------------------------------------- capability sync
    def sync_capabilities(self) -> None:
        """Write the effective official capabilities into the database."""
        status = self.get_status()
        manifest = OfficialTikTokProvider()
        now = self._clock()
        read_authorized = (
            status.state == "connected"
            and status.configured
            and REQUIRED_READ_SCOPE in status.granted_scopes
        )
        with self._db.session() as session:
            source = session.scalar(
                select(DataSource).where(DataSource.source_name == OFFICIAL_PROVIDER_NAME)
            )
            if source is None:
                source = DataSource(
                    source_name=OFFICIAL_PROVIDER_NAME,
                    source_type=manifest.source_type,
                )
                session.add(source)
            source.source_type = manifest.source_type
            source.enabled = bool(status.configured)
            if read_authorized:
                source.authorization_status = AuthorizationStatus.AUTHORIZED.value
            elif status.configured:
                source.authorization_status = AuthorizationStatus.PENDING.value
            else:
                source.authorization_status = AuthorizationStatus.NOT_AUTHORIZED.value
            source.last_checked_at = status.verified_at
            source.last_error = status.last_error

            for spec in manifest.capabilities():
                row = session.scalar(
                    select(ProviderCapability).where(
                        ProviderCapability.provider_name == OFFICIAL_PROVIDER_NAME,
                        ProviderCapability.capability_name == spec.capability_name,
                    )
                )
                if row is None:
                    row = ProviderCapability(
                        provider_name=OFFICIAL_PROVIDER_NAME,
                        capability_name=spec.capability_name,
                    )
                    session.add(row)
                if spec.capability_name == CapabilityName.READ_ACCOUNT.value:
                    if read_authorized:
                        row.is_supported = True
                        row.authorization_status = AuthorizationStatus.AUTHORIZED.value
                        row.verified_at = status.verified_at or now
                        row.notes = READ_ACCOUNT_AUTHORIZED_NOTE
                    else:
                        row.is_supported = False
                        row.authorization_status = (
                            AuthorizationStatus.PENDING.value
                            if status.configured
                            else AuthorizationStatus.NOT_AUTHORIZED.value
                        )
                        row.verified_at = None
                        row.notes = READ_ACCOUNT_UNAVAILABLE_NOTE
                else:
                    # Discovery, Follow and Unfollow are never authorized by
                    # TikTok's official APIs.
                    row.is_supported = False
                    row.authorization_status = AuthorizationStatus.NOT_AUTHORIZED.value
                    row.verified_at = None
                    row.notes = spec.notes

    # ------------------------------------------------------------- OAuth flow
    def start_oauth(self) -> str:
        """Return the official authorization URL (no network call is made)."""
        config, error = self._config_or_none()
        if config is None:
            raise ConnectorNotConfiguredError(error or "not_configured")
        url, _state = self._connector.start_authorization(config)
        return url

    def complete_oauth(self, code: str | None, state: str | None, error: str | None = None) -> ConnectorStatus:
        """Finish OAuth after the loopback callback; persist tokens securely."""
        if error:
            self._connector.cancel_pending()
            code_error = "oauth_denied" if str(error).strip().lower() in {"access_denied", "user_denied"} else "oauth_error"
            self._last_error = code_error
            self.sync_capabilities()
            raise OAuthError(code_error)
        config, config_error = self._config_or_none()
        if config is None:
            self._connector.cancel_pending()
            raise ConnectorNotConfiguredError(config_error or "not_configured")
        try:
            session = self._connector.exchange_code(config, code or "", state or "")
            session = self._attach_verified_profile(config, session)
            self._credentials.save_session_json(session.to_json())
        except CredentialError as exc:
            self._last_error = "credential_store_error"
            self.sync_capabilities()
            raise ConnectorError("credential_store_error") from exc
        except ConnectorError as exc:
            self._last_error = exc.code
            self.sync_capabilities()
            raise
        self._last_error = None
        self.sync_capabilities()
        return self.get_status()

    def _attach_verified_profile(self, config: OfficialConnectorConfig, session: OAuthSession) -> OAuthSession:
        """Mark the session verified and cache public display info when possible."""
        now = self._clock()
        session = self._replace_session(session, verified_at=now)
        if REQUIRED_READ_SCOPE not in session.granted_scopes:
            return session
        try:
            profile = self._connector.fetch_own_profile(session)
        except ConnectorError:
            # Token exchange already succeeded; a failed best-effort profile
            # fetch must not discard valid tokens or invent profile data.
            return session
        return self._replace_session(
            session,
            open_id=profile.open_id or session.open_id,
            display_name=profile.display_name,
            username=profile.username,
        )

    @staticmethod
    def _replace_session(session: OAuthSession, **changes) -> OAuthSession:
        from dataclasses import replace

        return replace(session, **changes)

    # ------------------------------------------------------------- connection
    def check_connection(self) -> ConnectorStatus:
        """Verify the token with a Display API call, refreshing when needed."""
        config, config_error = self._config_or_none()
        if config is None:
            self._last_error = config_error or "not_configured"
            self.sync_capabilities()
            return self.get_status()
        session, session_error = self._load_session()
        if session is None:
            self._last_error = session_error or "not_connected"
            self.sync_capabilities()
            return self.get_status()

        try:
            now = self._clock()
            session = self._ensure_fresh_session(config, session, now)
            profile, session = self._fetch_profile_with_retry(config, session)
            now = self._clock()
            session = self._replace_session(
                session,
                verified_at=now,
                display_name=profile.display_name or session.display_name,
                username=profile.username or session.username,
                open_id=profile.open_id or session.open_id,
            )
            self._credentials.save_session_json(session.to_json())
            self._last_error = None
        except ConnectorError as exc:
            self._last_error = exc.code
        except CredentialError:
            self._last_error = "credential_store_error"
        self.sync_capabilities()
        return self.get_status()

    def _ensure_fresh_session(
        self, config: OfficialConnectorConfig, session: OAuthSession, now: datetime
    ) -> OAuthSession:
        if not session.access_token_expired(now):
            return session
        return self._refresh_session(config, session, now)

    def _refresh_session(
        self, config: OfficialConnectorConfig, session: OAuthSession, now: datetime
    ) -> OAuthSession:
        if session.refresh_token_expired(now):
            raise OAuthError("token_refresh_failed")
        try:
            refreshed = self._connector.refresh_tokens(config, session)
        except OAuthError:
            # TikTok rejected the refresh token; mark the local session expired
            # so the UI asks the user to sign in again.
            expired = self._replace_session(session, expires_at=now, refresh_expires_at=now)
            try:
                self._credentials.save_session_json(expired.to_json())
            except CredentialError:
                pass
            raise
        try:
            self._credentials.save_session_json(refreshed.to_json())
        except CredentialError as exc:
            raise ConnectorError("credential_store_error") from exc
        return refreshed

    def _fetch_profile_with_retry(self, config: OfficialConnectorConfig, session: OAuthSession):
        """Fetch the profile, refreshing the token once on a 401.

        Returns ``(profile, session_used)`` so a refreshed session is persisted.
        """
        try:
            return self._connector.fetch_own_profile(session), session
        except AuthenticationError as exc:
            now = self._clock()
            if exc.code == "authentication_expired" and not session.refresh_token_expired(now):
                refreshed = self._refresh_session(config, session, now)
                return self._connector.fetch_own_profile(refreshed), refreshed
            raise

    def disconnect(self) -> DisconnectResult:
        """Revoke at TikTok (best effort), clear local tokens, sync capabilities."""
        config, _config_error = self._config_or_none()
        session, _session_error = self._load_session()
        revoked = False
        error_code: str | None = None
        if session is not None:
            if config is None:
                error_code = "not_configured"
            else:
                try:
                    revoked = bool(self._connector.revoke(config, session))
                except ConnectorError as exc:
                    error_code = exc.code
                except Exception:
                    logger.exception("Unexpected failure while revoking the TikTok token")
                    error_code = "revoke_failed"
        try:
            self._credentials.clear_session()
        except CredentialError:
            error_code = error_code or "credential_store_error"
        self._connector.cancel_pending()
        self._last_error = None
        self.sync_capabilities()
        return DisconnectResult(revoked=revoked, error_code=error_code, status=self.get_status())

    # --------------------------------------------------- Operation Manager hook
    def executor_for(self, operation_type: str):
        """Return an executor for Follow/Unfollow only if officially available.

        TikTok's official APIs (Login Kit + Display API + Content Posting +
        Research tools) provide no Follow/Unfollow endpoint or scope, and this
        connector implements none. Always ``None`` so operations stay
        ``Unsupported``.
        """
        return None


__all__ = [
    "ConnectorService",
    "ConnectorStatus",
    "DisconnectResult",
    "ALLOWED_SCOPES",
    "READ_ACCOUNT_AUTHORIZED_NOTE",
    "READ_ACCOUNT_UNAVAILABLE_NOTE",
]
