"""Data export service: accounts, operations, keywords and logs to CSV / JSON.

Security notes
--------------
* Only business data from the local SQLite database is exported. OAuth tokens
  and the Client Secret live in Windows Credential Manager and are never part
  of any export. ``app_settings`` is intentionally not exported either.
* CSV files are UTF-8 **with BOM** so Excel opens Arabic text correctly, and
  text cells starting with formula characters (``=``, ``+``, ``-``, ``@``,
  tab, carriage return) are prefixed with a single quote to prevent CSV
  formula injection when opened in a spreadsheet application.
* Files are written atomically inside the local ``exports/`` directory.
"""

from __future__ import annotations

import csv
import io
import json
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import select

from app.config import APP_NAME, VERSION
from app.database.database import Database
from app.database.models import (
    DataSource,
    DiscoveredAccount,
    OperationLog,
    OperationQueue,
    SearchKeyword,
    utcnow,
)
from app.services.operation_query_service import REMOVED_EVENT

SUPPORTED_FORMATS: tuple[str, ...] = ("csv", "json")
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
_TIMESTAMP_FORMAT = "%Y%m%d_%H%M%S"


class ExportError(Exception):
    """Export failure with a stable, localisable code."""

    def __init__(self, code: str = "export_failed", message: str | None = None) -> None:
        self.code = code
        super().__init__(message or code)


@dataclass(frozen=True)
class ExportResult:
    path: Path
    format: str
    kind: str  # accounts | operations | all
    record_count: int


def _iso_utc(value: datetime | None) -> str | None:
    if value is None:
        return None
    aware = value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)
    return aware.isoformat().replace("+00:00", "Z")


def csv_safe(value: Any) -> Any:
    """Neutralise spreadsheet formula prefixes in CSV text cells."""
    if isinstance(value, str) and value and value[0] in _FORMULA_PREFIXES:
        return "'" + value
    return value


class ExportService:
    def __init__(self, database: Database, exports_dir: str | Path, *, clock=utcnow) -> None:
        self._db = database
        self._exports_dir = Path(exports_dir)
        self._clock = clock

    @property
    def exports_dir(self) -> Path:
        return self._exports_dir

    # ------------------------------------------------------------- public API
    def export_accounts(self, fmt: str = "csv") -> ExportResult:
        fmt = self._validate_format(fmt)
        rows = self._load_accounts()
        path = self._target_path("accounts", fmt)
        if fmt == "csv":
            self._write_csv(path, rows, self._ACCOUNT_COLUMNS)
        else:
            self._write_json(path, {"exported_at": _iso_utc(self._clock()), "accounts": rows})
        return ExportResult(path=path, format=fmt, kind="accounts", record_count=len(rows))

    def export_operations(self, fmt: str = "csv") -> ExportResult:
        fmt = self._validate_format(fmt)
        rows = self._load_operations()
        path = self._target_path("operations", fmt)
        if fmt == "csv":
            self._write_csv(path, rows, self._OPERATION_COLUMNS)
        else:
            self._write_json(path, {"exported_at": _iso_utc(self._clock()), "operations": rows})
        return ExportResult(path=path, format=fmt, kind="operations", record_count=len(rows))

    def export_all_json(self) -> ExportResult:
        accounts = self._load_accounts()
        operations = self._load_operations()
        keywords = self._load_keywords()
        logs = self._load_logs()
        payload = {
            "application": APP_NAME,
            "version": VERSION,
            "exported_at": _iso_utc(self._clock()),
            "accounts": accounts,
            "operations": operations,
            "keywords": keywords,
            "operation_logs": logs,
        }
        path = self._target_path("tikfollow_all", "json")
        self._write_json(path, payload)
        total = len(accounts) + len(operations) + len(keywords) + len(logs)
        return ExportResult(path=path, format="json", kind="all", record_count=total)

    # ----------------------------------------------------------- data loading
    _ACCOUNT_COLUMNS: tuple[str, ...] = (
        "id",
        "username",
        "display_name",
        "profile_url",
        "bio",
        "country",
        "account_type",
        "followers_count",
        "following_count",
        "profile_image_url",
        "source",
        "discovery_keyword",
        "relevance_score",
        "classification",
        "first_seen_at",
        "last_seen_at",
    )

    _OPERATION_COLUMNS: tuple[str, ...] = (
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
    )

    def _load_accounts(self) -> list[dict[str, Any]]:
        with self._db.session() as session:
            rows = session.execute(
                select(DiscoveredAccount, DataSource.source_name)
                .outerjoin(DataSource, DiscoveredAccount.source_id == DataSource.id)
                .order_by(DiscoveredAccount.id)
            ).all()
            return [
                {
                    "id": account.id,
                    "username": account.username,
                    "display_name": account.display_name,
                    "profile_url": account.profile_url,
                    "bio": account.bio,
                    "country": account.country,
                    "account_type": account.account_type,
                    "followers_count": account.followers_count,
                    "following_count": account.following_count,
                    "profile_image_url": account.profile_image_url,
                    "source": source_name,
                    "discovery_keyword": account.discovery_keyword,
                    "relevance_score": account.relevance_score,
                    "classification": account.classification,
                    "first_seen_at": _iso_utc(account.first_seen_at),
                    "last_seen_at": _iso_utc(account.last_seen_at),
                }
                for account, source_name in rows
            ]

    def _load_operations(self) -> list[dict[str, Any]]:
        with self._db.session() as session:
            removed_ids = set(
                session.scalars(
                    select(OperationLog.operation_id).where(OperationLog.event_type == REMOVED_EVENT)
                ).all()
            )
            rows = session.execute(
                select(OperationQueue, DiscoveredAccount.username)
                .join(DiscoveredAccount, OperationQueue.account_id == DiscoveredAccount.id)
                .order_by(OperationQueue.id)
            ).all()
            return [
                {
                    "id": operation.id,
                    "operation_type": operation.operation_type,
                    "username": username,
                    "status": operation.status,
                    "reason": operation.reason,
                    "source_provider": operation.source_provider,
                    "created_at": _iso_utc(operation.created_at),
                    "started_at": _iso_utc(operation.started_at),
                    "completed_at": _iso_utc(operation.completed_at),
                    "result_message": operation.result_message,
                    "error_message": operation.error_message,
                    "in_queue": operation.id not in removed_ids,
                }
                for operation, username in rows
            ]

    def _load_keywords(self) -> list[dict[str, Any]]:
        with self._db.session() as session:
            rows = session.scalars(select(SearchKeyword).order_by(SearchKeyword.id)).all()
            return [
                {
                    "keyword": row.keyword,
                    "language": row.language,
                    "enabled": row.enabled,
                    "created_at": _iso_utc(row.created_at),
                }
                for row in rows
            ]

    def _load_logs(self) -> list[dict[str, Any]]:
        with self._db.session() as session:
            rows = session.scalars(select(OperationLog).order_by(OperationLog.id)).all()
            return [
                {
                    "operation_id": row.operation_id,
                    "event_type": row.event_type,
                    "previous_status": row.previous_status,
                    "new_status": row.new_status,
                    "details": row.details,
                    "created_at": _iso_utc(row.created_at),
                }
                for row in rows
            ]

    # ---------------------------------------------------------------- writing
    @staticmethod
    def _validate_format(fmt: str) -> str:
        value = (fmt or "").strip().lower()
        if value not in SUPPORTED_FORMATS:
            raise ExportError("unsupported_format")
        return value

    def _ensure_dir(self) -> None:
        try:
            self._exports_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise ExportError("export_failed") from exc

    def _target_path(self, stem: str, fmt: str) -> Path:
        self._ensure_dir()
        stamp = self._clock().strftime(_TIMESTAMP_FORMAT)
        suffix = f".{fmt}"
        base = f"{stem}_{stamp}"
        candidate = self._exports_dir / f"{base}{suffix}"
        counter = 2
        while candidate.exists():
            candidate = self._exports_dir / f"{base}_{counter}{suffix}"
            counter += 1
        return candidate

    def _write_csv(self, path: Path, rows: list[dict[str, Any]], columns: tuple[str, ...]) -> None:
        buffer = io.StringIO(newline="")
        writer = csv.writer(buffer, lineterminator="\r\n")
        writer.writerow(columns)
        for row in rows:
            writer.writerow([csv_safe(row.get(column)) if row.get(column) is not None else "" for column in columns])
        data = buffer.getvalue().encode("utf-8-sig")
        self._atomic_write(path, data)

    def _write_json(self, path: Path, payload: Any) -> None:
        try:
            text = json.dumps(payload, ensure_ascii=False, indent=2)
        except (TypeError, ValueError) as exc:  # pragma: no cover - defensive
            raise ExportError("export_failed") from exc
        self._atomic_write(path, (text + "\n").encode("utf-8"))

    @staticmethod
    def _atomic_write(path: Path, data: bytes) -> None:
        tmp = path.with_name(path.name + ".tmp")
        try:
            tmp.write_bytes(data)
            os.replace(tmp, path)
        except OSError as exc:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            raise ExportError("export_failed") from exc


__all__ = [
    "ExportError",
    "ExportResult",
    "ExportService",
    "SUPPORTED_FORMATS",
    "csv_safe",
]
