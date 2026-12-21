"""Common base class and layout helpers for application pages."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QScrollArea, QVBoxLayout, QWidget

from app.context import AppContext


class BasePage(QWidget):
    """A page is a plain widget that knows how to reload and re-translate."""

    TITLE_KEY: str = ""
    SUBTITLE_KEY: str = ""

    def __init__(self, context: AppContext, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctx = context
        self.tr = context.translator.tr

    def refresh(self) -> None:  # pragma: no cover - overridden by pages
        raise NotImplementedError

    def retranslate(self) -> None:  # pragma: no cover - overridden by pages
        raise NotImplementedError


def make_scroll_layout(page: QWidget) -> QVBoxLayout:
    """Fill ``page`` with a vertical scroll area and return its content layout."""
    outer = QVBoxLayout(page)
    outer.setContentsMargins(0, 0, 0, 0)
    outer.setSpacing(0)

    scroll = QScrollArea(page)
    scroll.setObjectName("pageScroll")
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.Shape.NoFrame)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

    content = QWidget()
    content.setObjectName("scrollContent")
    layout = QVBoxLayout(content)
    layout.setContentsMargins(0, 0, 4, 8)
    layout.setSpacing(16)

    scroll.setWidget(content)
    outer.addWidget(scroll)

    page.scroll_area = scroll  # type: ignore[attr-defined]
    page.scroll_content = content  # type: ignore[attr-defined]
    return layout
