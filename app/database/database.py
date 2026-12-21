"""Database engine and session management (SQLite + SQLAlchemy 2.0)."""

from __future__ import annotations

import logging
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from sqlalchemy import create_engine, event, inspect
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.database.models import Base

logger = logging.getLogger(__name__)

_SQLITE_PREFIX = "sqlite:///"


def sqlite_file_path(url: str) -> Path | None:
    """Return the file path of a file-based SQLite URL, otherwise ``None``."""
    if not url.startswith(_SQLITE_PREFIX):
        return None
    raw = url[len(_SQLITE_PREFIX):]
    if not raw or raw == ":memory:":
        return None
    return Path(raw)


def _enable_sqlite_foreign_keys(dbapi_connection, _connection_record) -> None:  # pragma: no cover - driver hook
    """SQLite disables foreign keys by default; enable them for every connection."""
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA foreign_keys=ON")
    finally:
        cursor.close()


class Database:
    """Owns the SQLAlchemy engine and session factory.

    A new instance is cheap and fully isolated, which lets tests run against
    temporary databases without touching the user's real data.
    """

    def __init__(self, url: str, *, echo: bool = False) -> None:
        self.url = url
        self.engine = self._create_engine(url, echo=echo)
        self.SessionLocal = sessionmaker(
            bind=self.engine, expire_on_commit=False, autoflush=False, future=True
        )

    @staticmethod
    def _create_engine(url: str, *, echo: bool) -> Engine:
        if not url.startswith("sqlite"):
            return create_engine(url, echo=echo, future=True)

        path = sqlite_file_path(url)
        if path is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
        kwargs: dict = {
            "echo": echo,
            "future": True,
            "connect_args": {"check_same_thread": False, "timeout": 15},
        }
        if path is None:
            # In-memory database: keep a single shared connection alive.
            kwargs["poolclass"] = StaticPool
        engine = create_engine(url, **kwargs)
        event.listen(engine, "connect", _enable_sqlite_foreign_keys)
        return engine

    def create_all(self) -> None:
        """Create every table and index declared on the ORM metadata."""
        Base.metadata.create_all(self.engine)

    def drop_all(self) -> None:
        """Drop all application tables (used by tests only)."""
        Base.metadata.drop_all(self.engine)

    def table_names(self) -> list[str]:
        return sorted(inspect(self.engine).get_table_names())

    @contextmanager
    def session(self) -> Iterator[Session]:
        """Transactional scope: commit on success, rollback on any error."""
        session = self.SessionLocal()
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def dispose(self) -> None:
        self.engine.dispose()
