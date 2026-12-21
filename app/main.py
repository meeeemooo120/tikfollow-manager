"""Application entry point for TikFollow Manager (PySide6 desktop app).

Run with::

    python -m app.main
    python -m app
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

if __package__ in (None, ""):  # allow `python app/main.py` and PyInstaller entry scripts
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication, QMessageBox

from app.config import APP_NAME, ORGANIZATION_NAME, VERSION, resolve_paths
from app.context import AppContext, create_context
from app.core.logging_setup import setup_logging, shutdown_logging
from app.ui.icons import make_icon
from app.ui.main_window import MainWindow
from app.ui.theme import APP_STYLESHEET, COLORS

# Explicit name: when this file is the entry script (``python app/main.py`` or
# the frozen PyInstaller launcher) ``__name__`` is ``"__main__"``, which is not
# under the ``app`` logger where the file handler is attached.
logger = logging.getLogger("app.main")


def build_application(argv: list[str] | None = None) -> QApplication:
    """Create (or reuse) the QApplication and apply the global theme."""
    existing = QApplication.instance()
    app: QApplication = existing if isinstance(existing, QApplication) else QApplication(
        list(argv) if argv is not None else sys.argv
    )
    app.setApplicationName(APP_NAME)
    app.setApplicationDisplayName(APP_NAME)
    app.setOrganizationName(ORGANIZATION_NAME)
    app.setApplicationVersion(VERSION)
    app.setStyle("Fusion")
    app.setFont(QFont("Segoe UI", 10))
    app.setStyleSheet(APP_STYLESHEET)
    return app


def create_main_window(context: AppContext) -> MainWindow:
    window = MainWindow(context)
    window.setWindowIcon(make_icon("repeat", COLORS["primary"], 64))
    return window


def _parse_args(argv: list[str]) -> tuple[argparse.Namespace, list[str]]:
    parser = argparse.ArgumentParser(
        prog="tikfollow-manager",
        description="TikFollow Manager — local desktop manager for TikTok follow-back discovery and queues.",
    )
    parser.add_argument(
        "--data-dir",
        help="Override the local data directory (default: %%LOCALAPPDATA%%\\TikFollowManager)",
    )
    parser.add_argument("--lang", choices=["ar", "en"], help="Set and persist the UI language")
    args, qt_args = parser.parse_known_args(argv)
    return args, qt_args


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv if argv is None else argv)
    args, qt_args = _parse_args(argv[1:])

    app = build_application([argv[0], *qt_args])

    # Local rotating log file (logs/tikfollow.log). If the data directory is
    # unusable we continue to the normal error dialog below without logging.
    log_handler: logging.Handler | None = None
    try:
        log_handler = setup_logging(resolve_paths(args.data_dir).logs_dir)
        logger.info("Starting %s %s", APP_NAME, VERSION)
    except Exception:
        log_handler = None

    context: AppContext | None = None
    try:
        try:
            context = create_context(data_dir=args.data_dir)
        except Exception as exc:  # database / filesystem failure: report and exit cleanly
            logger.exception("Failed to initialise the local database")
            QMessageBox.critical(
                None,
                APP_NAME,
                f"تعذر تهيئة قاعدة البيانات المحلية.\nCould not initialize the local database.\n\n{exc}",
            )
            return 1

        if args.lang and args.lang != context.translator.language:
            context.settings.set_language(args.lang)
            context.translator.set_language(args.lang)

        logger.info("Local database ready: %s", context.paths.db_path)
        window = create_main_window(context)
        window.show()
        exit_code = app.exec()
        logger.info("Application exited with code %s", exit_code)
        return exit_code
    finally:
        if context is not None:
            context.close()
        shutdown_logging(log_handler)


if __name__ == "__main__":
    raise SystemExit(main())
