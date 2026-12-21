"""Security & compliance acceptance tests (PRD §18 الأمان + §4.2)."""

from __future__ import annotations

import logging
import re
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import pytest
from sqlalchemy import select

from app.core.logging_setup import setup_logging, shutdown_logging
from app.database.models import (
    AppSetting,
    Base,
    DataSource,
    ProviderCapability,
)
from app.providers.base_provider import CapabilityNotSupportedError, SearchRequest
from app.providers.official_connector import OfficialTikTokProvider
from app.providers.transport import HttpResponse
from app.security.credential_manager import SERVICE_NAME

ROOT = Path(__file__).resolve().parents[1]
SECRET = "super_secret_value_123"
ACCESS = "act.security-access-token"
REFRESH = "rft.security-refresh-token"
CLIENT_KEY = "aw_client_key_123"
REDIRECT = "http://127.0.0.1:51234/callback"


class FakeTransport:
    def __init__(self) -> None:
        self.calls: list[SimpleNamespace] = []
        self.responses: list[HttpResponse] = []

    def queue(self, body, status: int = 200, headers: dict | None = None) -> None:
        self.responses.append(HttpResponse(status=status, body=body, headers=headers or {}))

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
            raise AssertionError("Unexpected HTTP request in security test")
        return self.responses.pop(0)


def _connect_connector(context, transport: FakeTransport) -> None:
    context.connector.set_http_transport(transport)
    context.connector.save_config(
        client_key=CLIENT_KEY,
        client_secret=SECRET,
        redirect_uri=REDIRECT,
        scopes=("user.info.basic", "user.info.stats"),
    )
    url = context.connector.start_oauth()
    state = parse_qs(urlparse(url).query)["state"][0]
    transport.queue(
        {
            "access_token": ACCESS,
            "expires_in": 7200,
            "refresh_token": REFRESH,
            "refresh_expires_in": 15_552_000,
            "open_id": "open-1",
            "scope": "user.info.basic,user.info.stats",
            "token_type": "Bearer",
        }
    )
    transport.queue(
        {
            "data": {
                "user": {
                    "open_id": "open-1",
                    "display_name": "Alice",
                    "follower_count": 1200,
                }
            },
            "error": {"code": "ok", "message": ""},
        }
    )
    context.connector.complete_oauth("auth-code-1", state)


# --------------------------------------------- no automation / unofficial API
def test_requirements_contain_no_browser_automation_or_scraping_libraries():
    dependencies = ""
    for name in ("requirements.txt", "requirements-dev.txt"):
        dependencies += (ROOT / name).read_text(encoding="utf-8").lower() + "\n"
    forbidden = (
        "selenium",
        "playwright",
        "pyppeteer",
        "undetected",
        "cloudscraper",
        "2captcha",
        "anticaptcha",
        "requests-html",
        "tiktok-scraper",
        "tiktokapi",
        "pytiktok",
        "instaloader",
        "mechanize",
        "httpx",
    )
    assert [item for item in forbidden if item in dependencies] == []


def test_application_source_has_no_automation_captcha_or_private_api_markers():
    markers = (
        "selenium",
        "playwright",
        "pyppeteer",
        "webdriver",
        "undetected_chromedriver",
        "2captcha",
        "anticaptcha",
        "cloudscraper",
        "execute_script",
        "chromedriver",
        "captcha",
        "tiktok.com/api/",
        "/api/follow",
        "/api/unfollow",
        "private_api",
    )
    hits: list[str] = []
    for path in (ROOT / "app").rglob("*.py"):
        text = path.read_text(encoding="utf-8").lower()
        for marker in markers:
            if marker in text:
                hits.append(f"{path.relative_to(ROOT)}: {marker}")
    assert hits == []


def test_official_connector_source_only_references_tiktok_official_hosts():
    source = (ROOT / "app" / "providers" / "official_connector.py").read_text(encoding="utf-8")
    hosts = set(re.findall(r"https://([A-Za-z0-9.\-]+)", source))
    assert hosts == {"www.tiktok.com", "open.tiktokapis.com"}
    assert "developers.tiktok.com" not in hosts


def test_official_provider_never_produces_discovery_results():
    provider = OfficialTikTokProvider()
    for capability in ("discover_accounts", "read_account", "follow", "unfollow"):
        assert provider.supports(capability) is False
    with pytest.raises(CapabilityNotSupportedError):
        provider.search(SearchRequest(keyword="Follow Back", language="en"))


# ------------------------------------------------------------ storage rules
def test_database_schema_contains_no_password_or_token_columns(context):
    forbidden_parts = ("password", "passwd", "token", "secret", "credential")
    offenders: list[str] = []
    for mapper in Base.registry.mappers:
        for column in mapper.columns:
            name = column.name.lower()
            if any(part in name for part in forbidden_parts):
                offenders.append(f"{mapper.class_.__name__}.{column.name}")
    assert offenders == []

    with context.database.session() as session:
        settings = session.scalars(select(AppSetting)).all()
        for row in settings:
            key = (row.setting_key or "").lower()
            value = (row.setting_value or "").lower()
            assert not any(part in key for part in forbidden_parts), row.setting_key
            assert "password" not in value
        # Non-sensitive connector settings only; no secret values anywhere.
        assert context.settings.get("official.client_key") == ""
        serialized = "\n".join(str(row.setting_value or "") for row in settings)
        assert SECRET not in serialized and ACCESS not in serialized and REFRESH not in serialized


def test_secrets_never_reach_database_logs_exports_or_backups(context):
    logs_dir = context.paths.logs_dir
    handler = setup_logging(logs_dir)
    logger = logging.getLogger("app.security_test")
    try:
        transport = FakeTransport()
        _connect_connector(context, transport)
        # One more authenticated check to exercise refresh/logging paths.
        transport.queue(
            {"data": {"user": {"open_id": "open-1", "display_name": "Alice"}}, "error": {"code": "ok"}}
        )
        status = context.connector.check_connection()
        assert status.state == "connected"
        logger.info("connector flow completed for %s", status.open_id)
    finally:
        shutdown_logging(handler)

    # Sanity: the secrets really do exist in the memory credential store.
    store = context.connector.credentials.store
    assert store.get_secret(SERVICE_NAME, "official_tiktok.client_secret") == SECRET
    assert ACCESS in (store.get_secret(SERVICE_NAME, "official_tiktok.session") or "")

    # Export everything and create a backup.
    context.exports.export_accounts("csv")
    context.exports.export_operations("json")
    all_export = context.exports.export_all_json()
    backup = context.backups.create_backup()

    log_text = "\n".join(
        path.read_text(encoding="utf-8", errors="replace")
        for path in logs_dir.glob("*")
        if path.is_file()
    )
    export_text = "\n".join(
        path.read_text(encoding="utf-8", errors="replace")
        for path in context.paths.exports_dir.glob("*")
        if path.is_file()
    )
    backup_bytes = backup.path.read_bytes()
    with context.database.session() as session:
        logical_db_text = "\n".join(
            [str(value or "") for value in session.scalars(select(AppSetting.setting_value))]
            + [str(value or "") for value in session.scalars(select(ProviderCapability.notes))]
            + [str(value or "") for value in session.scalars(select(DataSource.last_error))]
        )

    assert "connector flow completed" in log_text  # the log file is real
    assert all_export.path.exists()
    for secret in (SECRET, ACCESS, REFRESH):
        assert secret not in log_text
        assert secret not in export_text
        assert secret not in logical_db_text
        assert secret.encode("utf-8") not in backup_bytes
    # And the backup still contains the non-secret application data.
    assert b"app_settings" in backup_bytes or backup.size_bytes > 0


def test_connector_transport_only_contacts_documented_official_endpoints(context):
    transport = FakeTransport()
    _connect_connector(context, transport)
    # check_connection (profile read) + disconnect (revoke).
    transport.queue(
        {"data": {"user": {"open_id": "open-1", "display_name": "Alice"}}, "error": {"code": "ok"}}
    )
    context.connector.check_connection()
    transport.queue(None)
    result = context.connector.disconnect()
    assert result.revoked is True

    allowed = {
        ("POST", "open.tiktokapis.com", "/v2/oauth/token/"),
        ("POST", "open.tiktokapis.com", "/v2/oauth/revoke/"),
        ("GET", "open.tiktokapis.com", "/v2/user/info/"),
    }
    assert transport.calls  # real calls were made through the injectable transport
    for call in transport.calls:
        parsed = urlparse(call.url)
        assert (call.method, parsed.hostname, parsed.path) in allowed
        # Secrets only travel in POST form bodies to the token/revoke endpoints.
        assert SECRET not in call.url and ACCESS not in call.url and REFRESH not in call.url
        if call.headers.get("Authorization"):
            assert parsed.path == "/v2/user/info/"
            assert call.headers["Authorization"] == f"Bearer {ACCESS}"
        if SECRET in call.data.values():
            assert (call.method, parsed.path) in {
                ("POST", "/v2/oauth/token/"),
                ("POST", "/v2/oauth/revoke/"),
            }
    # No follow/unfollow or discovery endpoint was ever requested (every call
    # matched the documented OAuth / own-profile endpoint allow-list above).
    requested_paths = {urlparse(call.url).path for call in transport.calls}
    assert requested_paths <= {"/v2/oauth/token/", "/v2/oauth/revoke/", "/v2/user/info/"}
    assert all("follow" not in path or path == "/v2/user/info/" for path in requested_paths)
