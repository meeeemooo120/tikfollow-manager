"""Export service tests: CSV/JSON content, Unicode, CSV safety, no secrets."""

from __future__ import annotations

import csv
import json
from datetime import datetime

import pytest
from sqlalchemy import select

from app.database.models import DataSource, DiscoveredAccount
from app.providers.transport import HttpResponse
from app.services.export_service import ExportError, ExportService, csv_safe

NOW = datetime(2026, 12, 22, 15, 30, 0)
SECRET = "super_secret_value_123"
ACCESS = "act.export-secret-token"
REFRESH = "rft.export-secret-token"


class FakeTransport:
    def __init__(self) -> None:
        self.responses: list[HttpResponse] = []

    def queue(self, body):
        self.responses.append(HttpResponse(status=200, body=body, headers={}))

    def request(self, method, url, *, headers=None, data=None, json_body=None, timeout=15.0):
        return self.responses.pop(0)


def _seed(context) -> None:
    with context.database.session() as session:
        source = session.scalar(select(DataSource).where(DataSource.source_name == "authorized_file_import"))
        assert source is not None
        session.add_all(
            [
                DiscoveredAccount(
                    username="alice.fb",
                    display_name="أليس",
                    profile_url="https://www.tiktok.com/@alice.fb",
                    bio="=SUM(A1:A2)",
                    country="SA",
                    account_type="personal",
                    followers_count=1200,
                    following_count=300,
                    profile_image_url="https://img.example/a.jpg",
                    source_id=source.id,
                    discovery_keyword="Follow Back",
                    relevance_score=94.0,
                    classification="high",
                    first_seen_at=datetime(2026, 12, 20, 10, 0, 0),
                    last_seen_at=datetime(2026, 12, 21, 11, 0, 0),
                ),
                DiscoveredAccount(
                    username="bob.store",
                    display_name="-danger",
                    profile_url="https://www.tiktok.com/@bob.store",
                    bio="+cmd|' /C calc'!A0",
                    country="EG",
                    account_type="business",
                    followers_count=5600,
                    discovery_keyword="F4F",
                    relevance_score=79.0,
                    classification="medium",
                    first_seen_at=datetime(2026, 12, 20, 10, 5, 0),
                    last_seen_at=datetime(2026, 12, 21, 11, 5, 0),
                    source_id=source.id,
                ),
            ]
        )
    with context.database.session() as session:
        accounts = {row.username: row for row in session.scalars(select(DiscoveredAccount))}
    alice, bob = accounts["alice.fb"].id, accounts["bob.store"].id
    manager = context.operation_manager
    op_follow = manager.add_follow(alice, reason="reason.added_from_discovery")
    op_unfollow = manager.add_unfollow(bob, "reason.inactive_public_data")
    context.operation_manager.refresh_operation_status(op_follow.id)
    manager.remove_from_queue(op_unfollow.id)


def _csv_rows(path) -> list[list[str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return list(csv.reader(handle))


def test_csv_safe_neutralises_formula_prefixes():
    assert csv_safe("=1+1") == "'=1+1"
    assert csv_safe("+cmd") == "'+cmd"
    assert csv_safe("-2+3") == "'-2+3"
    assert csv_safe("@SUM") == "'@SUM"
    assert csv_safe("\t=1") == "'\t=1"
    assert csv_safe("\r=1") == "'\r=1"
    assert csv_safe("normal text") == "normal text"
    assert csv_safe("أليس") == "أليس"
    assert csv_safe(None) is None
    assert csv_safe(1200) == 1200
    assert csv_safe("'already") == "'already"


def test_export_accounts_csv_has_bom_utf8_and_safe_cells(context):
    _seed(context)
    service = ExportService(context.database, context.paths.exports_dir, clock=lambda: NOW)
    result = service.export_accounts("csv")

    assert result.kind == "accounts" and result.format == "csv" and result.record_count == 2
    assert result.path.parent == context.paths.exports_dir
    assert result.path.name == "accounts_20261222_153000.csv"
    raw = result.path.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")  # UTF-8 BOM for Excel

    rows = _csv_rows(result.path)
    assert rows[0][:4] == ["id", "username", "display_name", "profile_url"]
    assert "source" in rows[0] and "relevance_score" in rows[0] and "last_seen_at" in rows[0]
    assert len(rows) == 3
    alice_row = dict(zip(rows[0], rows[1]))
    bob_row = dict(zip(rows[0], rows[2]))
    assert alice_row["username"] == "alice.fb"  # normalised, no '@'
    assert alice_row["display_name"] == "أليس"
    assert alice_row["bio"] == "'=SUM(A1:A2)"  # formula neutralised
    assert alice_row["source"] == "authorized_file_import"
    assert alice_row["followers_count"] == "1200"
    assert alice_row["relevance_score"] == "94.0"
    assert alice_row["first_seen_at"] == "2026-12-20T10:00:00Z"
    assert alice_row["last_seen_at"] == "2026-12-21T11:00:00Z"
    assert bob_row["display_name"] == "'-danger"
    assert bob_row["bio"] == "'+cmd|' /C calc'!A0"
    assert "أليس".encode("utf-8") in raw


def test_export_accounts_json_is_clean_unicode_and_not_sanitised(context):
    _seed(context)
    service = ExportService(context.database, context.paths.exports_dir, clock=lambda: NOW)
    result = service.export_accounts("json")

    raw = result.path.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf")
    assert "أليس".encode("utf-8") in raw  # ensure_ascii=False
    payload = json.loads(raw.decode("utf-8"))
    assert payload["exported_at"] == "2026-12-22T15:30:00Z"
    assert [row["username"] for row in payload["accounts"]] == ["alice.fb", "bob.store"]
    # JSON is data, not a spreadsheet formula context: raw values are kept.
    assert payload["accounts"][0]["bio"] == "=SUM(A1:A2)"
    assert payload["accounts"][1]["display_name"] == "-danger"
    assert payload["accounts"][0]["source"] == "authorized_file_import"
    assert payload["accounts"][0]["classification"] == "high"


def test_export_operations_csv_and_json_include_all_statuses_and_queue_flag(context):
    _seed(context)
    service = ExportService(context.database, context.paths.exports_dir, clock=lambda: NOW)

    csv_result = service.export_operations("csv")
    rows = _csv_rows(csv_result.path)
    assert csv_result.record_count == 2  # follow + unfollow (both kept in history)
    header = rows[0]
    assert header == [
        "id",
        "operation_type",
        "username",
        "status",
        "reason",
        "source_provider",
        "created_at",
        "started_at",
        "completed_at",
        "result_message",
        "error_message",
        "in_queue",
    ]
    records = [dict(zip(header, row)) for row in rows[1:]]
    assert [(r["operation_type"], r["username"], r["status"]) for r in records] == [
        ("follow", "alice.fb", "unsupported"),
        ("unfollow", "bob.store", "unsupported"),
    ]
    assert records[0]["reason"] == "reason.added_from_discovery"
    assert records[0]["in_queue"] == "True"
    assert records[1]["reason"] == "reason.inactive_public_data"
    assert records[1]["in_queue"] == "False"  # removed from queue view, kept in history
    assert records[0]["created_at"].endswith("Z")
    assert records[0]["started_at"] == "" and records[0]["completed_at"] == ""

    json_result = service.export_operations("json")
    payload = json.loads(json_result.path.read_text(encoding="utf-8"))
    assert json_result.record_count == 2
    assert payload["operations"][0]["operation_type"] == "follow"
    assert payload["operations"][0]["in_queue"] is True
    assert payload["operations"][1]["in_queue"] is False
    assert payload["operations"][0]["started_at"] is None


def test_export_all_json_contains_business_data_and_no_secrets(context):
    _seed(context)
    # Connect the official connector so real secrets/tokens exist in memory.
    transport = FakeTransport()
    context.connector.set_http_transport(transport)
    context.connector.save_config(
        client_key="aw_client_key_123",
        client_secret=SECRET,
        redirect_uri="http://127.0.0.1:51234/callback",
        scopes="user.info.basic",
    )
    url = context.connector.start_oauth()
    from urllib.parse import parse_qs, urlparse

    state = parse_qs(urlparse(url).query)["state"][0]
    transport.queue(
        {
            "access_token": ACCESS,
            "expires_in": 7200,
            "refresh_token": REFRESH,
            "refresh_expires_in": 15552000,
            "open_id": "open-1",
            "scope": "user.info.basic",
            "token_type": "Bearer",
        }
    )
    transport.queue({"data": {"user": {"open_id": "open-1", "display_name": "Alice"}}, "error": {"code": "ok"}})
    context.connector.complete_oauth("code-1", state)

    service = ExportService(context.database, context.paths.exports_dir, clock=lambda: NOW)
    result = service.export_all_json()
    text = result.path.read_text(encoding="utf-8")
    payload = json.loads(text)

    assert result.kind == "all" and result.format == "json"
    assert payload["application"] == "TikFollow Manager"
    assert payload["version"] == "2.0.0"
    assert payload["exported_at"] == "2026-12-22T15:30:00Z"
    assert len(payload["accounts"]) == 2
    assert len(payload["operations"]) == 2
    assert len(payload["keywords"]) == 15
    assert len(payload["operation_logs"]) == 4  # 2 logs per operation (created + check/removal)
    expected_total = len(payload["accounts"]) + len(payload["operations"]) + len(payload["keywords"]) + len(payload["operation_logs"])
    assert result.record_count == expected_total
    assert "app_settings" not in text and "client_secret" not in text and "access_token" not in text
    for secret in (SECRET, ACCESS, REFRESH):
        assert secret not in text


def test_export_empty_database_still_produces_valid_files(context):
    service = ExportService(context.database, context.paths.exports_dir, clock=lambda: NOW)
    accounts = service.export_accounts("csv")
    rows = _csv_rows(accounts.path)
    assert len(rows) == 1 and accounts.record_count == 0  # header only
    operations = service.export_operations("json")
    payload = json.loads(operations.path.read_text(encoding="utf-8"))
    assert payload["operations"] == [] and operations.record_count == 0
    all_result = service.export_all_json()
    all_payload = json.loads(all_result.path.read_text(encoding="utf-8"))
    assert all_payload["accounts"] == [] and all_payload["operations"] == []
    assert len(all_payload["keywords"]) == 15
    assert all_result.record_count == 15


def test_export_rejects_unknown_format_and_directory_failures(context, tmp_path):
    service = ExportService(context.database, context.paths.exports_dir, clock=lambda: NOW)
    with pytest.raises(ExportError) as excinfo:
        service.export_accounts("xml")
    assert excinfo.value.code == "unsupported_format"
    with pytest.raises(ExportError) as excinfo:
        service.export_operations("xlsx")
    assert excinfo.value.code == "unsupported_format"
    assert list(context.paths.exports_dir.glob("*")) == []

    blocker = tmp_path / "blocked_exports"
    blocker.write_text("x", encoding="utf-8")
    broken = ExportService(context.database, blocker, clock=lambda: NOW)
    with pytest.raises(ExportError) as excinfo:
        broken.export_accounts("csv")
    assert excinfo.value.code == "export_failed"


def test_export_filenames_are_unique_for_the_same_timestamp(context):
    _seed(context)
    service = ExportService(context.database, context.paths.exports_dir, clock=lambda: NOW)
    first = service.export_accounts("csv")
    second = service.export_accounts("csv")
    third = service.export_accounts("csv")
    names = {first.path.name, second.path.name, third.path.name}
    assert len(names) == 3
    assert first.path.name == "accounts_20261222_153000.csv"
    assert second.path.name == "accounts_20261222_153000_2.csv"
    assert third.path.name == "accounts_20261222_153000_3.csv"
    assert all(path.exists() for path in (first.path, second.path, third.path))
    # No leftover temporary files.
    assert not list(context.paths.exports_dir.glob("*.tmp"))
