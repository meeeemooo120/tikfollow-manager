"""SQLite backup / restore service (PRD §20: النسخ الاحتياطي).

* Backups are created with SQLite's online backup API into the local
  ``backups/`` folder, validated with ``PRAGMA integrity_check`` and written
  atomically.
* A backup is validated (integrity + required application tables) before it
  may replace the live database. Restoring first creates an automatic
  ``pre_restore`` safety backup of the current database (best effort).
* The SQLAlchemy engine is disposed around the restore so new connections read
  the restored file. Only files directly inside ``backups/`` are accepted, so
  path traversal cannot delete or restore arbitrary files.
"""

from __future__ import annotations

import os
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from app.database.database import Database, sqlite_file_path
from app.database.models import utcnow

BACKUP_SUFFIX = ".db"
_TIMESTAMP_FORMAT = "%Y%m%d_%H%M%S"
REQUIRED_TABLES: frozenset[str] = frozenset(
    {
        "app_settings",
        "data_sources",
        "discovered_accounts",
        "operation_logs",
        "operation_queue",
        "provider_capabilities",
        "search_keywords",
    }
)


class BackupError(Exception):
    """Backup/restore failure with a stable, localisable code."""

    def __init__(self, code: str = "backup_failed", message: str | None = None) -> None:
        self.code = code
        super().__init__(message or code)


@dataclass(frozen=True)
class BackupInfo:
    name: str
    path: Path
    size_bytes: int
    created_at: datetime  # naive UTC derived from file mtime


@dataclass(frozen=True)
class RestoreResult:
    restored_from: str
    pre_restore_backup: str | None
    integrity_ok: bool = True


class BackupService:
    def __init__(self, database: Database, backup_dir: str | Path, *, clock=utcnow) -> None:
        self._db = database
        self._backup_dir = Path(backup_dir)
        self._clock = clock

    @property
    def backup_dir(self) -> Path:
        return self._backup_dir

    # ------------------------------------------------------------- database path
    def _database_file(self) -> Path:
        path = sqlite_file_path(self._db.url)
        if path is None:
            raise BackupError("not_supported")
        return path

    # ------------------------------------------------------------------ backup
    def create_backup(self, prefix: str = "backup") -> BackupInfo:
        """Create a consistent backup copy of the live SQLite database."""
        db_path = self._database_file()
        if not db_path.is_file():
            raise BackupError("database_missing")
        try:
            self._backup_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise BackupError("backup_failed") from exc

        target = self._unique_target(prefix)
        tmp = target.with_name(target.name + ".tmp")
        source: sqlite3.Connection | None = None
        destination: sqlite3.Connection | None = None
        try:
            if tmp.exists():
                tmp.unlink()
            source = sqlite3.connect(str(db_path), timeout=15)
            destination = sqlite3.connect(str(tmp))
            source.backup(destination)
            destination.commit()
            check = destination.execute("PRAGMA integrity_check").fetchone()
            if not check or str(check[0]).lower() != "ok":
                raise BackupError("integrity_failed")
            destination.close()
            destination = None
            source.close()
            source = None
            os.replace(tmp, target)
            # Keep file mtime aligned with the service clock (deterministic
            # "created_at" for listings and tests).
            try:
                stamp = self._clock().replace(tzinfo=timezone.utc).timestamp()
                os.utime(target, (stamp, stamp))
            except (OSError, ValueError):
                pass
        except BackupError:
            self._safe_unlink(tmp)
            raise
        except (sqlite3.Error, OSError) as exc:
            self._safe_unlink(tmp)
            raise BackupError("backup_failed") from exc
        finally:
            for connection in (destination, source):
                if connection is not None:
                    try:
                        connection.close()
                    except sqlite3.Error:
                        pass
        return self._info_for(target)

    def list_backups(self) -> list[BackupInfo]:
        if not self._backup_dir.is_dir():
            return []
        items: list[BackupInfo] = []
        try:
            for path in self._backup_dir.iterdir():
                if path.is_file() and path.suffix.lower() == BACKUP_SUFFIX:
                    try:
                        items.append(self._info_for(path))
                    except OSError:
                        continue
        except OSError:
            return []
        items.sort(key=lambda item: (item.created_at, item.name), reverse=True)
        return items

    def delete_backup(self, name: str) -> None:
        path = self._resolve_backup(name)
        try:
            path.unlink()
        except FileNotFoundError as exc:
            raise BackupError("backup_not_found") from exc
        except OSError as exc:
            raise BackupError("backup_failed") from exc

    # ----------------------------------------------------------------- restore
    def restore_backup(self, name: str) -> RestoreResult:
        """Validate and restore a backup over the live database."""
        source_path = self._resolve_backup(name)
        self._validate_backup_file(source_path)
        db_path = self._database_file()
        try:
            db_path.parent.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise BackupError("restore_failed") from exc

        # Safety copy of the current database before overwriting it.
        pre_restore: str | None = None
        try:
            pre_restore = self.create_backup(prefix="pre_restore").name
        except BackupError:
            pre_restore = None

        # Close pooled connections and replace the database through SQLite's
        # backup API so the destination is updated page-consistently.
        self._db.engine.dispose()
        src: sqlite3.Connection | None = None
        dst: sqlite3.Connection | None = None
        try:
            src = sqlite3.connect(str(source_path), timeout=15)
            dst = sqlite3.connect(str(db_path), timeout=15)
            src.backup(dst)
            dst.commit()
            check = dst.execute("PRAGMA integrity_check").fetchone()
            if not check or str(check[0]).lower() != "ok":
                raise BackupError("restore_failed")
        except BackupError:
            raise
        except (sqlite3.Error, OSError) as exc:
            raise BackupError("restore_failed") from exc
        finally:
            for connection in (dst, src):
                if connection is not None:
                    try:
                        connection.close()
                    except sqlite3.Error:
                        pass
            # Ensure the next session opens fresh connections to the restored file.
            self._db.engine.dispose()
        return RestoreResult(
            restored_from=source_path.name,
            pre_restore_backup=pre_restore,
            integrity_ok=True,
        )

    # --------------------------------------------------------------- internals
    def _info_for(self, path: Path) -> BackupInfo:
        stat = path.stat()
        created = datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).replace(tzinfo=None)
        return BackupInfo(
            name=path.name,
            path=path,
            size_bytes=stat.st_size,
            created_at=created,
        )

    def _unique_target(self, prefix: str) -> Path:
        safe_prefix = "".join(ch for ch in str(prefix) if ch.isalnum() or ch in "_-") or "backup"
        stamp = self._clock().strftime(_TIMESTAMP_FORMAT)
        base = f"{safe_prefix}_{stamp}"
        candidate = self._backup_dir / f"{base}{BACKUP_SUFFIX}"
        counter = 2
        while candidate.exists() or candidate.with_name(candidate.name + ".tmp").exists():
            candidate = self._backup_dir / f"{base}_{counter}{BACKUP_SUFFIX}"
            counter += 1
        return candidate

    def _resolve_backup(self, name: str) -> Path:
        raw = str(name or "").strip()
        if (
            not raw
            or raw in {".", ".."}
            or os.path.basename(raw) != raw
            or "/" in raw
            or "\\" in raw
            or not raw.lower().endswith(BACKUP_SUFFIX)
        ):
            raise BackupError("invalid_backup_name")
        directory = self._backup_dir.resolve()
        candidate = (directory / raw).resolve()
        if candidate.parent != directory:
            raise BackupError("invalid_backup_name")
        if not candidate.is_file():
            raise BackupError("backup_not_found")
        return candidate

    @staticmethod
    def _validate_backup_file(path: Path) -> None:
        try:
            uri = f"file:{path.as_posix()}?mode=ro"
            connection = sqlite3.connect(uri, uri=True, timeout=10)
        except sqlite3.Error as exc:
            raise BackupError("invalid_backup") from exc
        try:
            try:
                check = connection.execute("PRAGMA integrity_check").fetchone()
            except sqlite3.DatabaseError as exc:
                raise BackupError("invalid_backup") from exc
            if not check or str(check[0]).lower() != "ok":
                raise BackupError("integrity_failed")
            tables = {
                str(row[0])
                for row in connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            if not REQUIRED_TABLES.issubset(tables):
                raise BackupError("invalid_backup")
        finally:
            try:
                connection.close()
            except sqlite3.Error:
                pass

    @staticmethod
    def _safe_unlink(path: Path) -> None:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass


__all__ = [
    "BACKUP_SUFFIX",
    "BackupError",
    "BackupInfo",
    "BackupService",
    "REQUIRED_TABLES",
    "RestoreResult",
]
