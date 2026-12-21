"""Application configuration, paths and version information."""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path

APP_NAME = "TikFollow Manager"
APP_SLUG = "TikFollowManager"
ORGANIZATION_NAME = "TikFollow Manager"
VERSION = "2.0.0"

DATA_DIR_ENV_VAR = "TIKFOLLOW_DATA_DIR"
DB_FILENAME = "tikfollow.db"


def default_data_dir() -> Path:
    """Return the per-user local data directory.

    Windows: ``%LOCALAPPDATA%\\TikFollowManager``.
    The location can be overridden with the ``TIKFOLLOW_DATA_DIR``
    environment variable (also used by the test-suite).
    """
    override = os.environ.get(DATA_DIR_ENV_VAR)
    if override:
        return Path(override).expanduser()
    if sys.platform == "win32":
        local_app_data = os.environ.get("LOCALAPPDATA")
        base = Path(local_app_data) if local_app_data else Path.home() / "AppData" / "Local"
        return base / APP_SLUG
    return Path.home() / f".{APP_SLUG.lower()}"


@dataclass(frozen=True)
class AppPaths:
    """All local directories used by the application (all data stays local)."""

    data_dir: Path

    @property
    def db_path(self) -> Path:
        return self.data_dir / DB_FILENAME

    @property
    def backup_dir(self) -> Path:
        return self.data_dir / "backups"

    @property
    def exports_dir(self) -> Path:
        return self.data_dir / "exports"

    @property
    def logs_dir(self) -> Path:
        return self.data_dir / "logs"

    def ensure(self) -> "AppPaths":
        for directory in (self.data_dir, self.backup_dir, self.exports_dir, self.logs_dir):
            directory.mkdir(parents=True, exist_ok=True)
        return self

    def sqlite_url(self) -> str:
        return f"sqlite:///{self.db_path.as_posix()}"


def resolve_paths(data_dir: str | Path | None = None) -> AppPaths:
    """Resolve and create the application directories."""
    base = Path(data_dir).expanduser() if data_dir is not None else default_data_dir()
    return AppPaths(data_dir=base.resolve()).ensure()
