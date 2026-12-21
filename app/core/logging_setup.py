"""File logging setup for the local ``logs/`` directory.

A rotating UTF-8 log file is attached to the ``app`` logger hierarchy. The
handler is returned so ``app.main`` can close and detach it on exit (important
on Windows, where an open file cannot be removed). Log records never include
OAuth tokens or the Client Secret: the connector and credential manager only
ever log/emit stable error codes and exception types.
"""

from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path

LOG_FILENAME = "tikfollow.log"
LOGGER_NAME = "app"
_FORMAT = "%(asctime)s | %(levelname)s | %(name)s | %(message)s"
_DATE_FORMAT = "%Y-%m-%d %H:%M:%S"


def setup_logging(
    logs_dir: str | Path,
    *,
    level: int = logging.INFO,
    max_bytes: int = 1_000_000,
    backup_count: int = 3,
) -> logging.Handler:
    """Attach a rotating file handler to the ``app`` logger and return it."""
    directory = Path(logs_dir)
    directory.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger(LOGGER_NAME)
    logger.setLevel(level)
    # Replace a previously attached handler (e.g. tests calling main twice).
    for existing in list(logger.handlers):
        if getattr(existing, "_tikfollow_file_handler", False):
            logger.removeHandler(existing)
            try:
                existing.close()
            except Exception:
                pass
    handler = RotatingFileHandler(
        directory / LOG_FILENAME,
        maxBytes=max_bytes,
        backupCount=backup_count,
        encoding="utf-8",
    )
    handler.setLevel(level)
    handler.setFormatter(logging.Formatter(_FORMAT, datefmt=_DATE_FORMAT))
    handler._tikfollow_file_handler = True  # type: ignore[attr-defined]
    logger.addHandler(handler)
    return handler


def shutdown_logging(handler: logging.Handler | None) -> None:
    """Flush, close and detach a handler created by :func:`setup_logging`."""
    if handler is None:
        return
    logger = logging.getLogger(LOGGER_NAME)
    logger.removeHandler(handler)
    try:
        handler.flush()
    finally:
        handler.close()


__all__ = ["LOG_FILENAME", "LOGGER_NAME", "setup_logging", "shutdown_logging"]
