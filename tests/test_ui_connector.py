"""UI tests for the official connector card and the loopback OAuth flow."""

from __future__ import annotations

import socket
import threading
import time
import urllib.error
import urllib.request
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

from app.providers.official_connector import AUTH_URL
from app.providers.transport import HttpResponse, TransportError
from app.security.credential_manager import SERVICE_NAME
from app.services.provider_service import ProviderService

CLIENT_KEY = "aw_client_key_123"
SECRET = "super_secret_value_123"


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
            )
        )
        if not self.responses:
            raise AssertionError("Unexpected HTTP request in UI test")
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


class FakeDesktop:
    def __init__(self) -> None:
        self.opened: list[str] = []

    def openUrl(self, url):  # noqa: N802 - Qt naming
        self.opened.append(url.toString())
        return True


def _token_payload(**overrides):
    payload = {
        "access_token": "act.ui-access",
        "expires_in": 7200,
        "refresh_token": "rft.ui-refresh",
        "refresh_expires_in": 15_552_000,
        "open_id": "open-ui-1",
        "scope": "user.info.basic,user.info.stats",
        "token_type": "Bearer",
    }
    payload.update(overrides)
    return payload


def _profile_payload(display_name: str = "Alice"):
    return {
        "data": {
            "user": {
                "open_id": "open-ui-1",
                "display_name": display_name,
                "avatar_url": "https://img.example/a.jpg",
                "follower_count": 1200,
                "following_count": 300,
                "likes_count": 50,
                "video_count": 7,
            }
        },
        "error": {"code": "ok", "message": ""},
    }


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _http_get(url: str, timeout: float = 5.0) -> tuple[int, str]:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            return int(response.status), response.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        return int(exc.code), exc.read().decode("utf-8", errors="replace")


def _wait_until(qapp, condition, timeout: float = 8.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        qapp.processEvents()
        if condition():
            return True
        time.sleep(0.01)
    qapp.processEvents()
    return bool(condition())


def _wait_task_idle(qapp, page, timeout: float = 8.0) -> None:
    assert _wait_until(
        qapp,
        lambda: (not page._connector_busy) and page._connector_worker is None,
        timeout,
    ), "connector background task did not finish"


def _open_settings(window, qapp):
    window.navigate(5)
    qapp.processEvents()
    return window.pages[5]


def _fill_form(page, *, key=CLIENT_KEY, secret=SECRET, redirect, scopes="user.info.basic,user.info.stats"):
    page.connector_client_key_edit.setText(key)
    page.connector_client_secret_edit.setText(secret)
    page.connector_redirect_uri_edit.setText(redirect)
    page.connector_scopes_edit.setText(scopes)


def _auth_params(url: str) -> dict[str, str]:
    parsed = urlparse(url)
    assert f"{parsed.scheme}://{parsed.netloc}{parsed.path}" == AUTH_URL
    return {key: values[0] for key, values in parse_qs(parsed.query).items()}


def _browser_callback(qapp, page, url: str) -> tuple[int, str]:
    """Simulate the system browser following TikTok's redirect to localhost."""
    holder: dict[str, tuple[int, str]] = {}

    def run() -> None:
        holder["response"] = _http_get(url)

    thread = threading.Thread(target=run)
    thread.start()
    assert _wait_until(
        qapp,
        lambda: (not page._connector_waiting)
        and (not page._connector_busy)
        and page._connector_worker is None
        and "response" in holder,
        timeout=10.0,
    ), "OAuth callback was not processed in time"
    thread.join(timeout=5)
    qapp.processEvents()
    return holder["response"]


def _configure_direct(context, redirect: str, scopes=("user.info.basic", "user.info.stats")):
    return context.connector.save_config(
        client_key=CLIENT_KEY,
        client_secret=SECRET,
        redirect_uri=redirect,
        scopes=scopes,
    )


# --------------------------------------------------------------------- card
def test_connector_card_initial_state_and_english_retranslation(window, context, qapp):
    tr = context.translator.tr
    page = _open_settings(window, qapp)

    assert page.connector_title.text() == tr("settings.connector.title")
    assert page.connector_subtitle.text() == tr("settings.connector.subtitle")
    assert page.connector_status_badge.text() == tr("connector.state.not_configured")
    assert page.connector_status_label.text() == tr("settings.connector.hint.not_configured")
    assert page.connector_client_key_edit.text() == ""
    assert page.connector_client_secret_edit.text() == ""
    assert page.connector_client_secret_edit.echoMode() == page.connector_client_secret_edit.EchoMode.Password
    assert page.connector_client_secret_edit.placeholderText() == tr("settings.connector.secret_placeholder")
    assert page.connector_redirect_uri_edit.text() == "http://localhost:8765/callback"
    assert page.connector_scopes_edit.text() == "user.info.basic"
    assert page.connector_scopes_hint.text() == tr("settings.connector.scopes_hint")
    assert page.connector_redirect_hint.text() == tr("settings.connector.redirect_hint")
    assert page.connector_save_button.text() == tr("settings.connector.save")
    assert page.connector_login_button.text() == tr("settings.connector.login")
    assert page.connector_check_button.text() == tr("settings.connector.check")
    assert page.connector_disconnect_button.text() == tr("settings.connector.disconnect")
    assert page.connector_note.text() == tr("settings.connector.note")

    assert page.connector_save_button.isEnabled() is True
    assert page.connector_login_button.isEnabled() is False  # not configured yet
    assert page.connector_check_button.isEnabled() is False
    assert page.connector_disconnect_button.isEnabled() is False
    assert page.connector_cancel_button.isHidden() is True
    assert page.connector_message.isHidden() is True
    # The encrypted/credential-store secret never appears anywhere in the UI.
    assert SECRET not in page.connector_status_label.text()

    # English retranslation of the whole card.
    window.lang_button.click()
    qapp.processEvents()
    assert page.connector_title.text() == "Official connector (TikTok Login Kit + Display API)"
    assert page.connector_status_badge.text() == "Not configured"
    assert page.connector_status_label.text() == (
        "Enter Client Key and Client Secret, then save settings to enable sign-in."
    )
    assert page.connector_login_button.text() == "Sign in with TikTok"
    assert page.connector_save_button.text() == "Save settings"
    assert page.connector_disconnect_button.text() == "Disconnect"
    assert page.connector_note.text().startswith("Discovery, Follow and Unfollow stay disabled")
    assert page.connector_scopes_hint.text().startswith("Official Login Kit scopes")


# ------------------------------------------------------------- save / config
def test_connector_save_validates_and_persists_configuration(window, context, qapp):
    tr = context.translator.tr
    page = _open_settings(window, qapp)
    redirect = "http://127.0.0.1:51234/callback"

    # Invalid client key.
    _fill_form(page, key="x", secret=SECRET, redirect=redirect)
    page.connector_save_button.click()
    qapp.processEvents()
    assert page.connector_message.isVisible()
    assert page.connector_message.objectName() == "feedbackError"
    assert page.connector_message.text() == tr("connector_error.invalid_client_key")
    assert context.settings.get("official.client_key") == ""

    # Invalid redirect URI (non-loopback host).
    _fill_form(page, key=CLIENT_KEY, secret=SECRET, redirect="http://example.com:51234/callback")
    page.connector_save_button.click()
    qapp.processEvents()
    assert page.connector_message.text() == tr("connector_error.invalid_redirect_uri")
    assert context.settings.get("official.redirect_uri") == "http://localhost:8765/callback"

    # Invalid scope.
    _fill_form(page, key=CLIENT_KEY, secret=SECRET, redirect=redirect, scopes="user.info.basic,follow.all")
    page.connector_save_button.click()
    qapp.processEvents()
    assert page.connector_message.text() == tr("connector_error.invalid_scopes")

    # First save without a client secret.
    _fill_form(page, key=CLIENT_KEY, secret="", redirect=redirect)
    page.connector_save_button.click()
    qapp.processEvents()
    assert page.connector_message.text() == tr("connector_error.invalid_client_secret")
    assert page.connector_login_button.isEnabled() is False

    # Valid save.
    _fill_form(page, key=CLIENT_KEY, secret=SECRET, redirect=redirect)
    page.connector_save_button.click()
    qapp.processEvents()
    assert page.connector_message.objectName() == "feedbackSuccess"
    assert page.connector_message.text() == tr("settings.connector.saved")
    assert page.connector_status_badge.text() == tr("connector.state.not_connected")
    assert page.connector_status_label.text() == tr("settings.connector.hint.not_connected")
    assert page.connector_client_secret_edit.text() == ""  # never echoed back
    assert page.connector_client_secret_edit.placeholderText() == tr(
        "settings.connector.secret_saved_placeholder"
    )
    assert page.connector_login_button.isEnabled() is True
    assert page.connector_check_button.isEnabled() is False
    assert page.connector_disconnect_button.isEnabled() is False
    assert context.settings.get("official.client_key") == CLIENT_KEY
    assert context.settings.get("official.redirect_uri") == redirect
    assert context.settings.get("official.scopes") == "user.info.basic,user.info.stats"
    store = context.connector.credentials.store
    assert store.get_secret(SERVICE_NAME, "official_tiktok.client_secret") == SECRET
    # The secret is never stored in plain settings / UI labels.
    with context.database.session() as session:
        from sqlalchemy import select

        from app.database.models import AppSetting

        assert all(SECRET not in str(value) for value in session.scalars(select(AppSetting.setting_value)))

    # Effective capabilities after configuration: read pending, everything else unauthorized.
    status = context.connector.get_status()
    assert status.configured is True and status.state == "not_connected"
    caps = {cap.capability_name: cap for cap in context.providers.list_capabilities()}
    assert caps["read_account"].is_supported is False
    assert caps["read_account"].authorization_status == "pending"
    for name in ("discover_accounts", "follow", "unfollow"):
        assert caps[name].is_supported is False
        assert caps[name].authorization_status == "not_authorized"

    # Saving again with a blank secret keeps the stored secret.
    _fill_form(page, key=CLIENT_KEY, secret="", redirect=redirect, scopes="user.info.basic")
    page.connector_save_button.click()
    qapp.processEvents()
    assert page.connector_message.text() == tr("settings.connector.saved")
    assert store.get_secret(SERVICE_NAME, "official_tiktok.client_secret") == SECRET
    assert page.connector_scopes_edit.text() == "user.info.basic"

    # English labels update while keeping the saved state.
    window.lang_button.click()
    qapp.processEvents()
    assert page.connector_status_badge.text() == "Not connected"
    assert page.connector_login_button.text() == "Sign in with TikTok"
    assert page.connector_login_button.isEnabled() is True
    assert page.connector_client_secret_edit.placeholderText() == (
        "Stored in Windows Credential Manager — leave blank to keep it"
    )


# ----------------------------------------------------------------- OAuth E2E
def test_connector_oauth_login_check_and_disconnect_flow(window, context, qapp, monkeypatch):
    tr = context.translator.tr
    transport = FakeTransport()
    context.connector.set_http_transport(transport)
    desktop = FakeDesktop()
    monkeypatch.setattr("app.ui.settings.QDesktopServices", desktop)

    port = _free_port()
    redirect = f"http://127.0.0.1:{port}/callback"
    page = _open_settings(window, qapp)
    _fill_form(page, redirect=redirect)
    page.connector_save_button.click()
    qapp.processEvents()
    assert page.connector_status_badge.text() == tr("connector.state.not_connected")

    # Start the official OAuth flow (loopback listener + system browser).
    page.connector_login_button.click()
    qapp.processEvents()
    assert page._connector_waiting is True
    assert page._oauth_server is not None and page._oauth_server.is_listening() is True
    assert page._oauth_server.port() == port
    assert page.connector_login_button.isEnabled() is False
    assert page.connector_cancel_button.isVisible() is True
    assert page.connector_save_button.isEnabled() is False
    assert page.connector_client_key_edit.isEnabled() is False
    assert tr("settings.connector.hint.waiting", redirect=redirect) in page.connector_status_label.text()
    assert len(desktop.opened) == 1
    auth_url = desktop.opened[0]
    params = _auth_params(auth_url)
    assert params["client_key"] == CLIENT_KEY
    assert params["redirect_uri"] == redirect
    assert params["response_type"] == "code"
    assert params["scope"] == "user.info.basic,user.info.stats"
    assert params["code_challenge_method"] == "S256"
    assert len(params["state"]) >= 32 and len(params["code_challenge"]) == 64
    assert SECRET not in auth_url  # the secret never reaches the browser
    assert transport.calls == []  # no network request until the callback arrives

    # Browser redirects to the loopback URI with code + state; token exchange
    # and the Display API profile read then run in the background worker.
    transport.queue_json(_token_payload())
    transport.queue_json(_profile_payload("Alice"))
    status_code, body = _browser_callback(
        qapp, page, f"{redirect}?code=auth-code-ui&state={params['state']}"
    )
    assert status_code == 200
    assert "تم استلام تسجيل الدخول" in body
    assert [call.method for call in transport.calls] == ["POST", "GET"]
    assert transport.calls[0].url.endswith("/v2/oauth/token/")
    assert transport.calls[0].data["code"] == "auth-code-ui"
    assert transport.calls[1].headers["Authorization"] == "Bearer act.ui-access"

    # UI reflects the connected state with the authorized account (never tokens).
    assert page.connector_status_badge.text() == tr("connector.state.connected")
    status_text = page.connector_status_label.text()
    assert tr("settings.connector.connected_as", account="Alice") in status_text
    assert tr("settings.connector.granted_scopes", scopes="user.info.basic, user.info.stats") in status_text
    assert tr("settings.connector.expires_at", time="").strip() in status_text
    assert tr("settings.connector.verified_at", time="").strip() in status_text
    assert page.connector_message.isVisible()
    assert page.connector_message.objectName() == "feedbackSuccess"
    assert tr("settings.connector.login_success") in page.connector_message.text()
    assert "Alice" in page.connector_message.text()
    assert page.connector_login_button.isEnabled() is True
    assert page.connector_cancel_button.isHidden() is True
    assert page.connector_check_button.isEnabled() is True
    assert page.connector_disconnect_button.isEnabled() is True
    assert page.connector_client_secret_edit.text() == ""
    assert "act.ui-access" not in status_text and "rft.ui-refresh" not in status_text
    store = context.connector.credentials.store
    assert "act.ui-access" in (store.get_secret(SERVICE_NAME, "official_tiktok.session") or "")
    caps = {cap.capability_name: cap for cap in context.providers.list_capabilities()}
    assert caps["read_account"].is_supported is True
    assert caps["read_account"].authorization_status == "authorized"
    assert caps["follow"].is_supported is False
    assert ProviderService(context.database).is_capability_supported("follow") is False

    # Check connection (Display API) in the background.
    transport.calls.clear()
    transport.queue_json(_profile_payload("Alice Checked"))
    page.connector_check_button.click()
    qapp.processEvents()
    assert page._connector_busy is True
    _wait_task_idle(qapp, page)
    assert [call.method for call in transport.calls] == ["GET"]
    assert page.connector_message.objectName() == "feedbackSuccess"
    assert page.connector_message.text() == tr("settings.connector.check_ok")
    assert "Alice Checked" in page.connector_status_label.text()

    # English retranslation while connected.
    window.lang_button.click()
    qapp.processEvents()
    assert page.connector_status_badge.text() == "Connected"
    english_status = page.connector_status_label.text()
    assert "Authorized account: Alice Checked" in english_status
    assert "Granted scopes: user.info.basic, user.info.stats" in english_status
    assert "Access token expires:" in english_status and "Last verified:" in english_status
    assert page.connector_message.isHidden() is True  # refresh clears transient messages
    assert page.connector_check_button.text() == "Check connection"
    assert page.connector_disconnect_button.text() == "Disconnect"

    # Disconnect: revoke at TikTok then clear local tokens (secret kept).
    transport.calls.clear()
    transport.queue(HttpResponse(status=200, body=None))
    page.connector_disconnect_button.click()
    qapp.processEvents()
    assert page._connector_busy is True
    _wait_task_idle(qapp, page)
    assert len(transport.calls) == 1
    assert transport.calls[0].url.endswith("/v2/oauth/revoke/")
    assert transport.calls[0].data["token"] == "act.ui-access"
    assert page.connector_status_badge.text() == "Not connected"
    assert page.connector_status_label.text() == (
        "Settings are saved. Press “Sign in with TikTok” to complete OAuth in your browser."
    )
    assert page.connector_message.objectName() == "feedbackSuccess"
    assert page.connector_message.text() == "Connector disconnected and tokens removed from the credential store."
    assert store.get_secret(SERVICE_NAME, "official_tiktok.session") is None
    assert store.get_secret(SERVICE_NAME, "official_tiktok.client_secret") == SECRET
    assert page.connector_login_button.isEnabled() is True
    assert page.connector_check_button.isEnabled() is False
    assert page.connector_disconnect_button.isEnabled() is False
    assert ProviderService(context.database).is_capability_supported("read_account") is False


# ---------------------------------------------------- cancel / errors in flow
def test_connector_cancel_and_error_callbacks_are_reported(window, context, qapp, monkeypatch):
    tr = context.translator.tr
    transport = FakeTransport()
    context.connector.set_http_transport(transport)
    desktop = FakeDesktop()
    monkeypatch.setattr("app.ui.settings.QDesktopServices", desktop)
    port = _free_port()
    redirect = f"http://127.0.0.1:{port}/callback"
    _configure_direct(context, redirect)
    page = _open_settings(window, qapp)

    # 1) Cancel while waiting.
    page.connector_login_button.click()
    qapp.processEvents()
    assert page._connector_waiting is True
    assert desktop.opened and _auth_params(desktop.opened[-1])["redirect_uri"] == redirect
    waiting_server = page._oauth_server
    page.connector_cancel_button.click()
    qapp.processEvents()
    assert page._connector_waiting is False
    assert page._oauth_server is None
    assert waiting_server is not None and waiting_server.is_listening() is False
    assert page.connector_cancel_button.isHidden() is True
    assert page.connector_login_button.isEnabled() is True
    assert page.connector_status_badge.text() == tr("connector.state.not_connected")
    assert page.connector_message.objectName() == "muted"
    assert page.connector_message.text() == tr("settings.connector.login_cancelled")
    assert transport.calls == []

    # 2) User denies consent at TikTok (error=access_denied).
    desktop.opened.clear()
    page.connector_login_button.click()
    qapp.processEvents()
    state = _auth_params(desktop.opened[-1])["state"]
    status_code, _body = _browser_callback(qapp, page, f"{redirect}?error=access_denied&state={state}")
    assert status_code == 200
    assert page.connector_message.objectName() == "feedbackError"
    assert page.connector_message.text() == tr("connector_error.oauth_denied")
    assert page.connector_status_badge.text() == tr("connector.state.not_connected")
    assert context.connector.credentials.get_session_json() is None
    assert transport.calls == []

    # 3) Tampered state → state mismatch, no token request.
    page.connector_login_button.click()
    qapp.processEvents()
    state = _auth_params(desktop.opened[-1])["state"]
    status_code, _body = _browser_callback(qapp, page, f"{redirect}?code=abc&state=wrong-{state}")
    assert status_code == 200
    assert page.connector_message.objectName() == "feedbackError"
    assert page.connector_message.text() == tr("connector_error.oauth_state_mismatch")
    assert transport.calls == []
    assert context.connector.credentials.get_session_json() is None

    # 4) Token exchange rejected → stable localised error, secrets not leaked.
    transport.calls.clear()
    transport.queue_json({"error": "invalid_request", "error_description": "bad redirect"}, status=400)
    page.connector_login_button.click()
    qapp.processEvents()
    state = _auth_params(desktop.opened[-1])["state"]
    status_code, _body = _browser_callback(qapp, page, f"{redirect}?code=bad-code&state={state}")
    assert status_code == 200
    assert [call.method for call in transport.calls] == ["POST"]
    assert page.connector_message.objectName() == "feedbackError"
    assert page.connector_message.text() == tr("connector_error.token_exchange_failed")
    assert SECRET not in page.connector_message.text()
    assert "bad-code" not in page.connector_message.text()
    assert page.connector_status_badge.text() == tr("connector.state.not_connected")
    assert page.connector_login_button.isEnabled() is True


def test_connector_check_and_disconnect_failures_are_shown(window, context, qapp):
    tr = context.translator.tr
    transport = FakeTransport()
    context.connector.set_http_transport(transport)
    redirect = f"http://127.0.0.1:{_free_port()}/callback"
    _configure_direct(context, redirect)
    url = context.connector.start_oauth()
    state = parse_qs(urlparse(url).query)["state"][0]
    transport.queue_json(_token_payload())
    transport.queue_json(_profile_payload("Alice"))
    context.connector.complete_oauth("auth-code-1", state)
    page = _open_settings(window, qapp)
    assert page.connector_status_badge.text() == tr("connector.state.connected")

    # Network failure while checking: session is kept and the error is shown.
    transport.queue(TransportError("network_error"))
    page.connector_check_button.click()
    qapp.processEvents()
    _wait_task_idle(qapp, page)
    assert page.connector_message.objectName() == "feedbackError"
    assert page.connector_message.text() == tr("connector_error.network_error")
    assert page.connector_status_badge.text() == tr("connector.state.connected")
    assert tr("connector_error.network_error") in page.connector_status_label.text()

    # Successful check clears the stored error.
    transport.queue_json(_profile_payload("Alice Again"))
    page.connector_check_button.click()
    qapp.processEvents()
    _wait_task_idle(qapp, page)
    assert page.connector_message.objectName() == "feedbackSuccess"
    assert page.connector_message.text() == tr("settings.connector.check_ok")
    assert tr("connector_error.network_error") not in page.connector_status_label.text()
    assert "Alice Again" in page.connector_status_label.text()

    # Disconnect still clears local tokens when TikTok revocation fails.
    transport.queue_json({"error": "invalid_request", "error_description": "bad token"}, status=400)
    page.connector_disconnect_button.click()
    qapp.processEvents()
    _wait_task_idle(qapp, page)
    expected = tr(
        "settings.connector.disconnected_revoke_failed",
        error=tr("connector_error.revoke_failed"),
    )
    assert page.connector_message.objectName() == "feedbackError"
    assert page.connector_message.text() == expected
    assert page.connector_status_badge.text() == tr("connector.state.not_connected")
    assert context.connector.credentials.get_session_json() is None
    assert context.connector.credentials.get_client_secret() == SECRET


# -------------------------------------------------------------- lifecycle
def test_closing_window_while_waiting_stops_loopback_listener(window, context, qapp, monkeypatch):
    transport = FakeTransport()
    context.connector.set_http_transport(transport)
    desktop = FakeDesktop()
    monkeypatch.setattr("app.ui.settings.QDesktopServices", desktop)
    redirect = f"http://127.0.0.1:{_free_port()}/callback"
    _configure_direct(context, redirect)
    page = _open_settings(window, qapp)

    page.connector_login_button.click()
    qapp.processEvents()
    server = page._oauth_server
    assert server is not None and page._connector_waiting is True and server.is_listening() is True
    port = server.port()

    window.close()
    qapp.processEvents()
    assert page._oauth_server is None
    assert page._connector_timeout.isActive() is False
    # The loopback port is released (nothing accepts connections anymore).
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(1.0)
        assert probe.connect_ex(("127.0.0.1", port)) != 0


def test_connected_state_is_restored_on_a_new_settings_window(window, context, qapp, monkeypatch):
    transport = FakeTransport()
    context.connector.set_http_transport(transport)
    redirect = f"http://127.0.0.1:{_free_port()}/callback"
    _configure_direct(context, redirect)
    url = context.connector.start_oauth()
    state = parse_qs(urlparse(url).query)["state"][0]
    transport.queue_json(_token_payload())
    transport.queue_json(_profile_payload("Alice Restored"))
    context.connector.complete_oauth("auth-code-1", state)

    # A brand-new SettingsPage refreshes from the credential store (no network).
    transport.calls.clear()
    window.navigate(5)
    qapp.processEvents()
    page = window.pages[5]
    tr = context.translator.tr
    assert page.connector_status_badge.text() == tr("connector.state.connected")
    assert "Alice Restored" in page.connector_status_label.text()
    assert page.connector_disconnect_button.isEnabled() is True
    assert page._connector_worker is None and page._connector_waiting is False
    assert transport.calls == []
