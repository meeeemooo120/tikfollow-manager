"""Logging setup tests: local rotating log file, clean attach/detach."""

from __future__ import annotations

import logging

from app.core.logging_setup import LOG_FILENAME, setup_logging, shutdown_logging


def test_main_module_logger_writes_to_the_app_log_file(tmp_path):
    """The frozen entry script runs as ``__main__``; its logger must still be
    under the ``app`` logger or startup records would never reach the file."""
    from app import main as main_module

    assert main_module.logger.name == "app.main"
    assert main_module.logger.parent is logging.getLogger("app")

    handler = setup_logging(tmp_path)
    try:
        main_module.logger.info("startup marker 123")
    finally:
        shutdown_logging(handler)
    assert "startup marker 123" in (tmp_path / LOG_FILENAME).read_text(encoding="utf-8")


def test_setup_logging_writes_file_and_detaches_handler(tmp_path):
    logs_dir = tmp_path / "logs"
    handler = setup_logging(logs_dir)
    app_logger = logging.getLogger("app")
    assert handler in app_logger.handlers

    logger = logging.getLogger("app.test_logging")
    logger.info("مرحبا log-line-123")

    shutdown_logging(handler)
    assert handler not in app_logger.handlers
    log_file = logs_dir / LOG_FILENAME
    assert log_file.exists()
    text = log_file.read_text(encoding="utf-8")
    assert "مرحبا log-line-123" in text
    assert "| INFO | app.test_logging |" in text


def test_setup_logging_replaces_previous_handler_and_leaves_root_untouched(tmp_path):
    root_before = list(logging.getLogger().handlers)
    first = setup_logging(tmp_path)
    second = setup_logging(tmp_path)
    try:
        app_logger = logging.getLogger("app")
        tagged = [h for h in app_logger.handlers if getattr(h, "_tikfollow_file_handler", False)]
        assert tagged == [second]
        assert first not in app_logger.handlers
        assert list(logging.getLogger().handlers) == root_before
    finally:
        shutdown_logging(second)


def test_rotation_creates_backup_files(tmp_path):
    handler = setup_logging(tmp_path, max_bytes=240, backup_count=2)
    logger = logging.getLogger("app.test_rotation")
    try:
        for index in range(40):
            logger.info("rotation line %02d %s", index, "x" * 50)
    finally:
        shutdown_logging(handler)
    names = sorted(path.name for path in tmp_path.iterdir())
    assert LOG_FILENAME in names
    assert f"{LOG_FILENAME}.1" in names
    # current file + at most `backup_count` rotated files
    assert len([name for name in names if name.startswith(LOG_FILENAME)]) <= 3


def test_file_logs_are_utf8_encoded(tmp_path):
    handler = setup_logging(tmp_path)
    logger = logging.getLogger("app.test_utf8")
    logger.info("نص عربي للاختبار")
    shutdown_logging(handler)
    raw = (tmp_path / LOG_FILENAME).read_bytes()
    assert "نص عربي للاختبار".encode("utf-8") in raw
