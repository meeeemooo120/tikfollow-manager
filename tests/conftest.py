"""Shared pytest fixtures.

The Qt platform is forced to ``offscreen`` so UI tests run headless without
touching the user's desktop or the real application data directory.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
# Never touch the real Windows Credential Manager from tests.
os.environ.setdefault("TIKFOLLOW_CREDENTIAL_BACKEND", "memory")

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pytest  # noqa: E402

from app.context import AppContext, create_context  # noqa: E402


@pytest.fixture(scope="session")
def qapp():
    """Session-wide QApplication with the real application theme applied."""
    from app.main import build_application

    app = build_application(["tikfollow-tests"])
    yield app


@pytest.fixture()
def context(tmp_path: Path) -> AppContext:
    """Fresh, seeded, fully isolated application context (temporary SQLite file)."""
    ctx = create_context(tmp_path / "data")
    try:
        yield ctx
    finally:
        ctx.close()


@pytest.fixture()
def window(qapp, context: AppContext):
    """Main window bound to the isolated context."""
    from app.main import create_main_window

    win = create_main_window(context)
    win.show()
    qapp.processEvents()
    try:
        yield win
    finally:
        win.close()
        win.deleteLater()
        qapp.processEvents()
