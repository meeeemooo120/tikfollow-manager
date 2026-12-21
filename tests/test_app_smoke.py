"""End-to-end smoke tests of the real entry point (``app.main:main``)."""

from __future__ import annotations

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QMessageBox

from app.context import create_context
from app.main import _parse_args, main


def test_cli_help_renders_without_format_errors(capsys):
    with pytest.raises(SystemExit) as excinfo:
        _parse_args(["--help"])
    assert excinfo.value.code == 0
    output = capsys.readouterr().out
    assert "--data-dir" in output
    assert "%LOCALAPPDATA%\\TikFollowManager" in output
    assert "--lang" in output


def test_cli_parses_known_arguments():
    args, qt_args = _parse_args(["--data-dir", "D:\\TikData", "--lang", "en", "-platform", "offscreen"])
    assert args.data_dir == "D:\\TikData"
    assert args.lang == "en"
    assert qt_args == ["-platform", "offscreen"]


def test_main_runs_full_event_loop_and_exits_cleanly(tmp_path, qapp):
    data_dir = tmp_path / "runtime"
    QTimer.singleShot(300, QApplication.instance().quit)

    exit_code = main(["tikfollow-manager", "--data-dir", str(data_dir), "--lang", "en"])

    assert exit_code == 0
    assert (data_dir / "tikfollow.db").exists()
    assert (data_dir / "backups").is_dir()
    assert (data_dir / "exports").is_dir()

    # The local rotating log file was written and its handler was closed on exit.
    import logging

    log_file = data_dir / "logs" / "tikfollow.log"
    assert log_file.exists()
    log_text = log_file.read_text(encoding="utf-8")
    assert "Starting TikFollow Manager" in log_text
    assert "Local database ready:" in log_text
    assert "Application exited with code 0" in log_text
    assert not [
        handler
        for handler in logging.getLogger("app").handlers
        if getattr(handler, "_tikfollow_file_handler", False)
    ]

    reopened = create_context(data_dir)
    try:
        assert reopened.settings.get_language() == "en"
    finally:
        reopened.close()


def test_main_reports_database_failure_without_crashing(tmp_path, qapp, monkeypatch):
    calls: list[tuple] = []
    monkeypatch.setattr(QMessageBox, "critical", staticmethod(lambda *args, **kwargs: calls.append(args)))

    blocker = tmp_path / "not-a-directory"
    blocker.write_text("file blocks directory creation", encoding="utf-8")

    exit_code = main(["tikfollow-manager", "--data-dir", str(blocker)])

    assert exit_code == 1
    assert len(calls) == 1
    assert "TikFollow Manager" in calls[0]
