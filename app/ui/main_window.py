"""Main application window: sidebar navigation, header and page stack."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from app.config import APP_NAME, VERSION
from app.context import AppContext
from app.ui.auto_follow import AutoFollowPage
from app.ui.auto_unfollow import AutoUnfollowPage
from app.ui.base_page import BasePage
from app.ui.dashboard import DashboardPage
from app.ui.discover import DiscoverPage
from app.ui.icons import make_icon
from app.ui.operation_history import OperationHistoryPage
from app.ui.settings import SettingsPage
from app.ui.theme import COLORS
from app.ui.widgets import NavButton

# (page id, navigation title key, icon name) — order matches the page stack.
_NAV_ITEMS: tuple[tuple[str, str, str], ...] = (
    ("dashboard", "nav.dashboard", "dashboard"),
    ("discover", "nav.discover", "search"),
    ("auto_follow", "nav.auto_follow", "user-plus"),
    ("auto_unfollow", "nav.auto_unfollow", "user-minus"),
    ("history", "nav.history", "history"),
    ("settings", "nav.settings", "settings"),
)


class MainWindow(QMainWindow):
    def __init__(self, context: AppContext, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctx = context
        self.translator = context.translator
        self.current_index = 0

        self.setWindowTitle(APP_NAME)
        self.setMinimumSize(1180, 760)
        self.resize(1380, 880)

        root = QWidget()
        root.setObjectName("appRoot")
        self.setCentralWidget(root)
        root_layout = QHBoxLayout(root)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        root_layout.addWidget(self._build_sidebar())
        root_layout.addWidget(self._build_content(), 1)

        self.translator.language_changed.connect(self.apply_language)
        self.apply_language(self.translator.language)
        self.navigate(0)

    # ----------------------------------------------------------- building
    def _build_sidebar(self) -> QWidget:
        sidebar = QWidget()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(256)
        sidebar.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)
        layout = QVBoxLayout(sidebar)
        layout.setContentsMargins(16, 22, 16, 18)
        layout.setSpacing(6)

        brand = QHBoxLayout()
        brand.setSpacing(12)
        logo = QLabel("TF")
        logo.setObjectName("brandLogo")
        logo.setFixedSize(44, 44)
        logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        brand_text = QVBoxLayout()
        brand_text.setSpacing(1)
        self.brand_title = QLabel("TikFollow Manager")
        self.brand_title.setObjectName("brandTitle")
        self.brand_subtitle = QLabel()
        self.brand_subtitle.setObjectName("brandSubtitle")
        self.brand_subtitle.setWordWrap(True)
        brand_text.addWidget(self.brand_title)
        brand_text.addWidget(self.brand_subtitle)
        brand.addWidget(logo)
        brand.addLayout(brand_text, 1)
        layout.addLayout(brand)
        layout.addSpacing(22)

        self.sidebar_section = QLabel()
        self.sidebar_section.setObjectName("sidebarSection")
        layout.addWidget(self.sidebar_section)
        layout.addSpacing(4)

        self.nav_group = QButtonGroup(self)
        self.nav_group.setExclusive(True)
        self.nav_buttons: list[NavButton] = []
        for index, (_page_id, _title_key, icon_name) in enumerate(_NAV_ITEMS):
            button = NavButton(icon_name, "")
            self.nav_group.addButton(button, index)
            button.clicked.connect(lambda _checked=False, idx=index: self.navigate(idx))
            layout.addWidget(button)
            self.nav_buttons.append(button)

        layout.addStretch(1)

        self.local_pill = QLabel()
        self.local_pill.setObjectName("localPill")
        self.local_pill.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.local_pill.setWordWrap(True)
        layout.addWidget(self.local_pill)
        layout.addSpacing(8)

        divider = QFrame()
        divider.setObjectName("sidebarDivider")
        divider.setFixedHeight(1)
        layout.addWidget(divider)
        layout.addSpacing(8)

        self.version_label = QLabel()
        self.version_label.setObjectName("sidebarFooter")
        self.version_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.version_label)

        self.sidebar = sidebar
        return sidebar

    def _build_content(self) -> QWidget:
        content = QWidget()
        content.setObjectName("contentArea")
        layout = QVBoxLayout(content)
        layout.setContentsMargins(28, 22, 28, 22)
        layout.setSpacing(16)

        header = QHBoxLayout()
        header.setSpacing(12)
        titles = QVBoxLayout()
        titles.setSpacing(2)
        self.page_title = QLabel()
        self.page_title.setObjectName("pageTitle")
        self.page_subtitle = QLabel()
        self.page_subtitle.setObjectName("pageSubtitle")
        self.page_subtitle.setWordWrap(True)
        titles.addWidget(self.page_title)
        titles.addWidget(self.page_subtitle)

        self.lang_button = QPushButton()
        self.lang_button.setObjectName("langButton")
        self.lang_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.lang_button.setIcon(make_icon("globe", COLORS["text"], 16))
        self.lang_button.clicked.connect(self.toggle_language)

        header.addLayout(titles, 1)
        header.addWidget(self.lang_button, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(header)

        self.stack = QStackedWidget()
        self.stack.setObjectName("pageStack")
        self.pages: list[BasePage] = [
            DashboardPage(self.ctx),
            DiscoverPage(self.ctx),
            AutoFollowPage(self.ctx),
            AutoUnfollowPage(self.ctx),
            OperationHistoryPage(self.ctx),
            SettingsPage(self.ctx),
        ]
        for page in self.pages:
            self.stack.addWidget(page)
        for page in self.pages:
            if isinstance(page, SettingsPage):
                page.data_restored.connect(self._on_data_restored)
        layout.addWidget(self.stack, 1)

        self.content = content
        return content

    # ------------------------------------------------------------- language
    @property
    def current_page(self) -> BasePage:
        return self.pages[self.current_index]

    def apply_language(self, language: str) -> None:  # noqa: ARG002 - signal payload
        """Re-apply direction, texts and page content for the active language."""
        tr = self.translator.tr
        direction = self.translator.layout_direction
        self.setLayoutDirection(direction)
        app = QApplication.instance()
        if app is not None:
            app.setLayoutDirection(direction)

        for button, (_page_id, title_key, _icon) in zip(self.nav_buttons, _NAV_ITEMS):
            button.set_text(tr(title_key))
        self.brand_subtitle.setText(tr("app.tagline"))
        self.sidebar_section.setText(tr("sidebar.section"))
        self.local_pill.setText(tr("sidebar.local_mode"))
        self.version_label.setText(tr("sidebar.version", version=VERSION))
        self.lang_button.setText(
            tr("header.switch_to_english") if self.translator.is_rtl else tr("header.switch_to_arabic")
        )
        self.lang_button.setToolTip(tr("header.language_tooltip"))

        for page in self.pages:
            page.retranslate()
        self._update_header()

    def toggle_language(self) -> None:
        target = "en" if self.translator.language == "ar" else "ar"
        self.ctx.settings.set_language(target)
        self.translator.set_language(target)

    # ----------------------------------------------------------- navigation
    def navigate(self, index: int) -> None:
        if not 0 <= index < len(self.pages):
            return
        self.current_index = index
        button = self.nav_buttons[index]
        if not button.isChecked():
            button.setChecked(True)
        self.stack.setCurrentIndex(index)
        self.pages[index].refresh()
        self._update_header()

    def _update_header(self) -> None:
        page = self.current_page
        self.page_title.setText(self.translator.tr(page.TITLE_KEY))
        self.page_subtitle.setText(self.translator.tr(page.SUBTITLE_KEY))

    def _on_data_restored(self) -> None:
        """Refresh every page (except Settings, which initiated the restore)."""
        for page in self.pages:
            if not isinstance(page, SettingsPage):
                page.refresh()
        self._update_header()

    def closeEvent(self, event: QCloseEvent) -> None:
        # Stop background work (e.g. a running discovery search) before closing.
        for page in self.pages:
            shutdown = getattr(page, "shutdown", None)
            if callable(shutdown):
                shutdown()
        super().closeEvent(event)
