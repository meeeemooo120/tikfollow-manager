"""Reusable UI building blocks (cards, badges, banners, tables, navigation)."""

from __future__ import annotations

from collections.abc import Iterable

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.ui.icons import make_pixmap


def repolish(widget: QWidget) -> None:
    """Re-apply the style sheet after a dynamic property changed."""
    style = widget.style()
    style.unpolish(widget)
    style.polish(widget)
    widget.update()


def _rgba(hex_color: str, alpha: float) -> str:
    color = QColor(hex_color)
    return f"rgba({color.red()}, {color.green()}, {color.blue()}, {round(alpha * 255)})"


class Card(QFrame):
    """White rounded panel used for every content block."""

    def __init__(self, parent: QWidget | None = None, *, padding: int = 20, spacing: int = 12) -> None:
        super().__init__(parent)
        self.setObjectName("card")
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(padding, padding, padding, padding)
        self.body.setSpacing(spacing)


class IconChip(QLabel):
    """Rounded, tinted square containing a line icon."""

    def __init__(
        self,
        icon_name: str,
        color: str,
        *,
        background: str | None = None,
        size: int = 36,
        icon_size: int = 18,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._icon_name = icon_name
        self._color = color
        self._icon_size = icon_size
        self.setFixedSize(size, size)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        background = background or _rgba(color, 0.12)
        self.setStyleSheet(f"background-color: {background}; border-radius: {max(8, size // 4)}px; border: none;")
        self._render()

    def _render(self) -> None:
        self.setPixmap(make_pixmap(self._icon_name, self._color, self._icon_size))

    def set_icon(self, icon_name: str) -> None:
        self._icon_name = icon_name
        self._render()


class StatCard(Card):
    """Dashboard KPI card: icon + title, big value, hint line."""

    def __init__(self, icon_name: str, accent: str, parent: QWidget | None = None) -> None:
        super().__init__(parent, padding=18, spacing=6)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        top = QHBoxLayout()
        top.setSpacing(10)
        self.icon_chip = IconChip(icon_name, accent, size=36, icon_size=17)
        self.title_label = QLabel()
        self.title_label.setObjectName("statTitle")
        self.title_label.setWordWrap(True)
        top.addWidget(self.icon_chip, 0, Qt.AlignmentFlag.AlignTop)
        top.addWidget(self.title_label, 1, Qt.AlignmentFlag.AlignVCenter)
        self.value_label = QLabel("0")
        self.value_label.setObjectName("statValue")
        self.hint_label = QLabel()
        self.hint_label.setObjectName("statHint")
        self.hint_label.setWordWrap(True)
        self.body.addLayout(top)
        self.body.addWidget(self.value_label)
        self.body.addWidget(self.hint_label)

    def set_labels(self, title: str, hint: str) -> None:
        self.title_label.setText(title)
        self.hint_label.setText(hint)

    def set_value(self, value: int | str) -> None:
        self.value_label.setText(str(value))


_BANNER_VARIANTS: dict[str, tuple[str, str, str, str, str]] = {
    # variant: (background, border, text colour, icon colour, icon name)
    "warning": ("#FFF7ED", "#FED7AA", "#9A3412", "#C2410C", "warning"),
    "info": ("#EFF6FF", "#BFDBFE", "#1E3A8A", "#2563EB", "info"),
    "danger": ("#FEF2F2", "#FECACA", "#991B1B", "#DC2626", "alert"),
    "success": ("#ECFDF5", "#A7F3D0", "#065F46", "#059669", "check-circle"),
}


class Banner(QFrame):
    """Inline notice used for capability / execution-policy messages."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("banner")
        self._variant = "warning"
        layout = QHBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(12)
        self.icon_label = QLabel()
        self.icon_label.setFixedSize(24, 24)
        self.icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.title_label = QLabel()
        self.title_label.setWordWrap(True)
        self.text_label = QLabel()
        self.text_label.setWordWrap(True)
        self.text_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        texts = QVBoxLayout()
        texts.setSpacing(3)
        texts.addWidget(self.title_label)
        texts.addWidget(self.text_label)
        layout.addWidget(self.icon_label, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(texts, 1)

    @property
    def variant(self) -> str:
        return self._variant

    def set_variant(self, variant: str) -> None:
        background, border, text_color, icon_color, icon_name = _BANNER_VARIANTS.get(
            variant, _BANNER_VARIANTS["info"]
        )
        self._variant = variant
        self.setStyleSheet(
            f"QFrame#banner {{ background-color: {background}; border: 1px solid {border}; border-radius: 12px; }}"
        )
        self.title_label.setStyleSheet(
            f"color: {text_color}; font-size: 13px; font-weight: 700; background: transparent; border: none;"
        )
        self.text_label.setStyleSheet(
            f"color: {text_color}; font-size: 12px; background: transparent; border: none;"
        )
        self.icon_label.setPixmap(make_pixmap(icon_name, icon_color, 20))

    def set_content(self, title: str, text: str, variant: str = "warning") -> None:
        self.set_variant(variant)
        self.title_label.setText(title)
        self.text_label.setText(text)


_BADGE_VARIANTS: dict[str, tuple[str, str]] = {
    "success": ("#DCFCE7", "#166534"),
    "danger": ("#FEE2E2", "#991B1B"),
    "warning": ("#FEF3C7", "#92400E"),
    "info": ("#DBEAFE", "#1E40AF"),
    "neutral": ("#E2E8F0", "#334155"),
    "purple": ("#EDE9FE", "#5B21B6"),
    "teal": ("#CCFBF1", "#115E59"),
}


class Badge(QLabel):
    """Small colour-coded pill used for statuses, authorization and support."""

    def __init__(self, text: str = "", variant: str = "neutral", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        self.set(text, variant)

    def set(self, text: str, variant: str = "neutral") -> None:
        background, foreground = _BADGE_VARIANTS.get(variant, _BADGE_VARIANTS["neutral"])
        self.setText(text)
        self.setStyleSheet(
            f"background-color: {background}; color: {foreground}; border-radius: 10px; "
            f"padding: 3px 10px; font-size: 11px; font-weight: 700; border: none;"
        )


class DataTable(QTableWidget):
    """Read-only, row-selecting table with consistent behaviour."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(0, 0, parent)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setAlternatingRowColors(True)
        self.setShowGrid(False)
        self.setWordWrap(False)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.verticalHeader().setVisible(False)
        self.verticalHeader().setDefaultSectionSize(42)
        self.horizontalHeader().setHighlightSections(False)
        self.horizontalHeader().setMinimumSectionSize(70)

    def set_headers(self, labels: list[str]) -> None:
        self.setColumnCount(len(labels))
        self.setHorizontalHeaderLabels(labels)
        self.setRowCount(0)

    def setup_columns(self, *, stretch: int | None = None, contents: Iterable[int] = ()) -> None:
        header = self.horizontalHeader()
        header.setStretchLastSection(stretch is None)
        for column in contents:
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        if stretch is not None:
            header.setSectionResizeMode(stretch, QHeaderView.ResizeMode.Stretch)

    def make_item(self, text: str, *, tooltip: str | None = None) -> QTableWidgetItem:
        item = QTableWidgetItem(text)
        if tooltip:
            item.setToolTip(tooltip)
        return item


class EmptyState(QWidget):
    """Friendly centred empty state with an icon, title and description."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumHeight(230)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(6)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.icon_chip = IconChip("list", "#64748B", background="#F1F5F9", size=54, icon_size=24)
        self.title_label = QLabel()
        self.title_label.setObjectName("emptyTitle")
        self.title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.title_label.setWordWrap(True)
        self.text_label = QLabel()
        self.text_label.setObjectName("emptyText")
        self.text_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.text_label.setWordWrap(True)
        layout.addWidget(self.icon_chip, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addSpacing(4)
        layout.addWidget(self.title_label)
        layout.addWidget(self.text_label)

    def set_content(self, title: str, text: str, icon_name: str | None = None) -> None:
        self.title_label.setText(title)
        self.text_label.setText(text)
        if icon_name:
            self.icon_chip.set_icon(icon_name)


class TablePanel(Card):
    """Card that shows either a data table or an empty state."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent, padding=0, spacing=0)
        self.table = DataTable()
        self.empty_state = EmptyState()
        self.body.addWidget(self.table)
        self.body.addWidget(self.empty_state)
        self.show_empty(True)

    def show_empty(self, empty: bool) -> None:
        self.table.setVisible(not empty)
        self.empty_state.setVisible(empty)


def clear_layout(layout) -> None:
    """Remove and schedule deletion of every item in ``layout``."""
    while layout.count():
        item = layout.takeAt(0)
        widget = item.widget()
        if widget is not None:
            widget.setParent(None)
            widget.deleteLater()
        elif item.layout() is not None:
            clear_layout(item.layout())


def badge_cell(text: str, variant: str) -> QWidget:
    """Wrap a :class:`Badge` for use as a table cell widget (RTL-safe)."""
    container = QWidget()
    container.setStyleSheet("background: transparent;")
    layout = QHBoxLayout(container)
    layout.setContentsMargins(10, 4, 10, 4)
    layout.addWidget(Badge(text, variant))
    layout.addStretch(1)
    return container


class NavButton(QPushButton):
    """Checkable sidebar navigation button with an icon and RTL-safe layout."""

    def __init__(self, icon_name: str, text: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._icon_name = icon_name
        self.setCheckable(True)
        self.setObjectName("navButton")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumHeight(46)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(16, 0, 16, 0)
        layout.setSpacing(12)
        self._icon_label = QLabel()
        self._icon_label.setFixedSize(20, 20)
        self._icon_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self._text_label = QLabel(text)
        self._text_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        layout.addWidget(self._icon_label)
        layout.addWidget(self._text_label)
        layout.addStretch(1)
        self.toggled.connect(self._apply_state)
        self._apply_state(False)

    @property
    def label_text(self) -> str:
        return self._text_label.text()

    def set_text(self, text: str) -> None:
        self._text_label.setText(text)

    def _apply_state(self, checked: bool) -> None:
        text_color = "#5EEAD4" if checked else "#CBD5E1"
        icon_color = "#5EEAD4" if checked else "#94A3B8"
        self._icon_label.setPixmap(make_pixmap(self._icon_name, icon_color, 19))
        self._text_label.setStyleSheet(
            f"color: {text_color}; font-size: 13px; font-weight: 600; background: transparent; border: none;"
        )
