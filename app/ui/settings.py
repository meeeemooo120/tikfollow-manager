"""Settings page: language, search defaults, keyword CRUD, connector and DB info.

Every control is wired to a real service and SQLite; nothing on this page is
decorative. Language changes and keyword edits take effect immediately.
"""

from __future__ import annotations

import logging

from PySide6.QtCore import Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from app.constants import (
    DEFAULT_OFFICIAL_REDIRECT_URI,
    DEFAULT_OFFICIAL_SCOPES,
    OPTION_ALL,
    SUPPORTED_LANGUAGES,
)
from app.context import AppContext
from app.providers.official_connector import ConnectorError
from app.security.oauth_loopback import OAuthLoopbackServer
from app.services.backup_service import BackupError, BackupInfo
from app.services.export_service import ExportError
from app.services.keyword_service import (
    DuplicateKeywordError,
    KeywordDTO,
    InvalidKeywordError,
    KeywordNotFoundError,
)
from app.services.provider_service import CapabilityInfo
from app.ui.base_page import BasePage, make_scroll_layout
from app.ui.dialogs import ask_confirmation
from app.ui.formatting import (
    auth_variant,
    backup_error_text,
    connector_error_text,
    export_error_text,
    format_datetime,
    search_languages_label,
)
from app.ui.icons import make_icon
from app.ui.theme import COLORS
from app.ui.widgets import Badge, Card, DataTable, IconChip, clear_layout, repolish

logger = logging.getLogger(__name__)

_TARGET_TYPES: tuple[str, ...] = ("personal", "business", "any")
_CONNECTOR_LOGIN_TIMEOUT_MS = 180_000


class _ConnectorTask(QThread):
    """Runs one network-bound connector call off the UI thread."""

    succeeded = Signal(object)
    failed = Signal(str)

    def __init__(self, fn, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._fn = fn

    def run(self) -> None:  # noqa: D401 - QThread entry point
        try:
            result = self._fn()
        except ConnectorError as exc:
            self.failed.emit(exc.code)
            return
        except Exception:
            logger.exception("Unexpected failure in connector task")
            self.failed.emit("unexpected")
            return
        self.succeeded.emit(result)

_CAPABILITY_ICONS: dict[str, str] = {
    "discover_accounts": "search",
    "read_account": "users",
    "follow": "user-plus",
    "unfollow": "user-minus",
}


class SettingsPage(BasePage):
    TITLE_KEY = "nav.settings"
    SUBTITLE_KEY = "page.settings.subtitle"

    #: Emitted after a successful database restore so other pages can refresh.
    data_restored = Signal()

    def __init__(self, context: AppContext, parent: QWidget | None = None) -> None:
        super().__init__(context, parent)
        self._syncing = False
        self._keywords: list[KeywordDTO] = []
        self._keyword_checkboxes: dict[int, QCheckBox] = {}
        self._keyword_delete_buttons: dict[int, QPushButton] = {}
        self._keyword_rows: dict[int, int] = {}
        self._backups: list[BackupInfo] = []

        # Official connector state (OAuth loopback + background network tasks)
        self._connector_busy = False
        self._connector_waiting = False
        self._connector_worker: _ConnectorTask | None = None
        self._oauth_server: OAuthLoopbackServer | None = None
        self._connector_timeout = QTimer(self)
        self._connector_timeout.setSingleShot(True)
        self._connector_timeout.setInterval(_CONNECTOR_LOGIN_TIMEOUT_MS)
        self._connector_timeout.timeout.connect(self._on_connector_timeout)

        layout = make_scroll_layout(self)
        self._build_language_card(layout)
        self._build_search_card(layout)
        self._build_keywords_card(layout)
        self._build_connector_card(layout)
        self._build_provider_card(layout)
        self._build_backup_card(layout)
        self._build_export_card(layout)
        self._build_database_card(layout)
        layout.addStretch(1)

    # ------------------------------------------------------------------ UI
    def _build_language_card(self, layout: QVBoxLayout) -> None:
        card = Card()
        self.lang_card = card
        self.lang_title = QLabel()
        self.lang_title.setObjectName("cardTitle")
        self.lang_title.setWordWrap(True)
        self.lang_subtitle = QLabel()
        self.lang_subtitle.setObjectName("cardSubtitle")
        self.lang_subtitle.setWordWrap(True)
        self.lang_field = QLabel()
        self.lang_field.setObjectName("fieldLabel")
        self.lang_combo = QComboBox()
        self.lang_combo.setMinimumWidth(280)
        self.lang_combo.setMaximumWidth(420)
        self.lang_combo.addItem("", "ar")
        self.lang_combo.addItem("", "en")
        self.lang_combo.currentIndexChanged.connect(self._on_language_changed)
        row = QHBoxLayout()
        row.setSpacing(12)
        row.addWidget(self.lang_field)
        row.addWidget(self.lang_combo, 1)
        row.addStretch(1)
        card.body.addWidget(self.lang_title)
        card.body.addWidget(self.lang_subtitle)
        card.body.addLayout(row)
        layout.addWidget(card)

    def _build_search_card(self, layout: QVBoxLayout) -> None:
        card = Card()
        self.search_card = card
        title_row = QHBoxLayout()
        self.search_title = QLabel()
        self.search_title.setObjectName("cardTitle")
        self.search_title.setWordWrap(True)
        self.saved_label = QLabel()
        self.saved_label.setObjectName("muted")
        title_row.addWidget(self.search_title, 1)
        title_row.addWidget(self.saved_label)
        self.search_subtitle = QLabel()
        self.search_subtitle.setObjectName("cardSubtitle")
        self.search_subtitle.setWordWrap(True)
        card.body.addLayout(title_row)
        card.body.addWidget(self.search_subtitle)

        grid = QGridLayout()
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(12)
        grid.setColumnStretch(1, 1)

        self.country_field = QLabel()
        self.country_field.setObjectName("fieldLabel")
        self.country_value = QLabel()
        self.country_value.setObjectName("valueText")
        self.field_field = QLabel()
        self.field_field.setObjectName("fieldLabel")
        self.field_value = QLabel()
        self.field_value.setObjectName("valueText")
        self.languages_field = QLabel()
        self.languages_field.setObjectName("fieldLabel")
        self.languages_value = QLabel()
        self.languages_value.setObjectName("valueText")
        self.target_field = QLabel()
        self.target_field.setObjectName("fieldLabel")
        self.target_combo = QComboBox()
        self.target_combo.setMaximumWidth(320)
        for value in _TARGET_TYPES:
            self.target_combo.addItem("", value)
        self.target_combo.currentIndexChanged.connect(self._on_target_changed)
        self.dedupe_check = QCheckBox()
        self.dedupe_check.toggled.connect(self._on_dedupe_toggled)

        grid.addWidget(self.country_field, 0, 0)
        grid.addWidget(self.country_value, 0, 1)
        grid.addWidget(self.field_field, 1, 0)
        grid.addWidget(self.field_value, 1, 1)
        grid.addWidget(self.languages_field, 2, 0)
        grid.addWidget(self.languages_value, 2, 1)
        grid.addWidget(self.target_field, 3, 0)
        grid.addWidget(self.target_combo, 3, 1)
        grid.addWidget(self.dedupe_check, 4, 1)
        card.body.addLayout(grid)
        layout.addWidget(card)

    def _build_keywords_card(self, layout: QVBoxLayout) -> None:
        card = Card()
        self.keywords_card = card
        self.keywords_title = QLabel()
        self.keywords_title.setObjectName("cardTitle")
        self.keywords_title.setWordWrap(True)
        self.keywords_subtitle = QLabel()
        self.keywords_subtitle.setObjectName("cardSubtitle")
        self.keywords_subtitle.setWordWrap(True)

        self.keyword_input = QLineEdit()
        self.keyword_input.setMaxLength(120)
        self.keyword_input.setClearButtonEnabled(True)
        self.keyword_input.returnPressed.connect(self._on_add_keyword)
        self.keyword_input.textChanged.connect(self._on_keyword_text_changed)
        self.keyword_lang_combo = QComboBox()
        self.keyword_lang_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.keyword_lang_combo.setMinimumWidth(200)
        self.keyword_lang_combo.addItem("", "")
        self.keyword_lang_combo.addItem("", "ar")
        self.keyword_lang_combo.addItem("", "en")
        self.add_keyword_button = QPushButton()
        self.add_keyword_button.setObjectName("primaryButton")
        self.add_keyword_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.add_keyword_button.setIcon(make_icon("plus", "#FFFFFF", 16))
        self.add_keyword_button.clicked.connect(self._on_add_keyword)

        input_row = QHBoxLayout()
        input_row.setSpacing(10)
        input_row.addWidget(self.keyword_input, 1)
        input_row.addWidget(self.keyword_lang_combo)
        input_row.addWidget(self.add_keyword_button)

        self.keyword_feedback = QLabel()
        self.keyword_feedback.setObjectName("feedbackError")
        self.keyword_feedback.setWordWrap(True)
        self.keyword_feedback.setVisible(False)

        self.keywords_table = DataTable()
        self.keywords_table.setMinimumHeight(250)
        self.keywords_table.setMaximumHeight(360)
        self.keywords_empty = QLabel()
        self.keywords_empty.setObjectName("muted")
        self.keywords_empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.keywords_empty.setMinimumHeight(90)
        self.keywords_empty.setWordWrap(True)

        card.body.addWidget(self.keywords_title)
        card.body.addWidget(self.keywords_subtitle)
        card.body.addLayout(input_row)
        card.body.addWidget(self.keyword_feedback)
        card.body.addWidget(self.keywords_table)
        card.body.addWidget(self.keywords_empty)
        layout.addWidget(card)

    def _build_provider_card(self, layout: QVBoxLayout) -> None:
        card = Card()
        self.provider_card = card
        self.provider_title = QLabel()
        self.provider_title.setObjectName("cardTitle")
        self.provider_title.setWordWrap(True)
        self.provider_subtitle = QLabel()
        self.provider_subtitle.setObjectName("cardSubtitle")
        self.provider_subtitle.setWordWrap(True)
        self.provider_rows = QWidget()
        self.provider_rows_layout = QVBoxLayout(self.provider_rows)
        self.provider_rows_layout.setContentsMargins(0, 0, 0, 0)
        self.provider_rows_layout.setSpacing(8)
        self.provider_empty = QLabel()
        self.provider_empty.setObjectName("muted")
        self.provider_empty.setWordWrap(True)
        self.provider_note = QLabel()
        self.provider_note.setObjectName("muted")
        self.provider_note.setWordWrap(True)
        card.body.addWidget(self.provider_title)
        card.body.addWidget(self.provider_subtitle)
        card.body.addWidget(self.provider_rows)
        card.body.addWidget(self.provider_empty)
        card.body.addWidget(self.provider_note)
        layout.addWidget(card)

    def _build_database_card(self, layout: QVBoxLayout) -> None:
        card = Card()
        self.db_card = card
        self.db_title = QLabel()
        self.db_title.setObjectName("cardTitle")
        self.db_title.setWordWrap(True)
        self.db_subtitle = QLabel()
        self.db_subtitle.setObjectName("cardSubtitle")
        self.db_subtitle.setWordWrap(True)
        self.db_path_caption = QLabel()
        self.db_path_caption.setObjectName("fieldLabel")
        self.db_path_value = QLabel(str(self.ctx.paths.db_path))
        self.db_path_value.setObjectName("pathValue")
        self.db_path_value.setWordWrap(True)
        self.db_path_value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.open_folder_button = QPushButton()
        self.open_folder_button.setObjectName("secondaryButton")
        self.open_folder_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.open_folder_button.setIcon(make_icon("folder", COLORS["text"], 16))
        self.open_folder_button.clicked.connect(self._open_data_folder)
        self.db_note = QLabel()
        self.db_note.setObjectName("muted")
        self.db_note.setWordWrap(True)
        card.body.addWidget(self.db_title)
        card.body.addWidget(self.db_subtitle)
        card.body.addWidget(self.db_path_caption)
        card.body.addWidget(self.db_path_value)
        button_row = QHBoxLayout()
        button_row.addWidget(self.open_folder_button)
        button_row.addStretch(1)
        card.body.addLayout(button_row)
        card.body.addWidget(self.db_note)
        layout.addWidget(card)

    # --------------------------------------------------- official connector
    def _build_connector_card(self, layout: QVBoxLayout) -> None:
        card = Card()
        self.connector_card = card

        title_row = QHBoxLayout()
        title_row.setSpacing(10)
        self.connector_title = QLabel()
        self.connector_title.setObjectName("cardTitle")
        self.connector_title.setWordWrap(True)
        self.connector_status_badge = Badge("", "neutral")
        title_row.addWidget(self.connector_title, 1)
        title_row.addWidget(self.connector_status_badge, 0, Qt.AlignmentFlag.AlignTop)
        card.body.addLayout(title_row)

        self.connector_subtitle = QLabel()
        self.connector_subtitle.setObjectName("cardSubtitle")
        self.connector_subtitle.setWordWrap(True)
        card.body.addWidget(self.connector_subtitle)

        self.connector_status_label = QLabel()
        self.connector_status_label.setObjectName("valueText")
        self.connector_status_label.setWordWrap(True)
        self.connector_status_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        card.body.addWidget(self.connector_status_label)

        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(10)
        grid.setColumnStretch(1, 1)

        self.connector_client_key_label = QLabel()
        self.connector_client_key_label.setObjectName("fieldLabel")
        self.connector_client_key_edit = QLineEdit()
        self.connector_client_key_edit.setMaxLength(128)
        self.connector_client_secret_label = QLabel()
        self.connector_client_secret_label.setObjectName("fieldLabel")
        self.connector_client_secret_edit = QLineEdit()
        self.connector_client_secret_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.connector_client_secret_edit.setMaxLength(256)
        self.connector_redirect_label = QLabel()
        self.connector_redirect_label.setObjectName("fieldLabel")
        self.connector_redirect_uri_edit = QLineEdit()
        self.connector_redirect_uri_edit.setMaxLength(512)
        self.connector_scopes_label = QLabel()
        self.connector_scopes_label.setObjectName("fieldLabel")
        self.connector_scopes_edit = QLineEdit()
        self.connector_scopes_edit.setMaxLength(256)

        rows = (
            (self.connector_client_key_label, self.connector_client_key_edit),
            (self.connector_client_secret_label, self.connector_client_secret_edit),
            (self.connector_redirect_label, self.connector_redirect_uri_edit),
            (self.connector_scopes_label, self.connector_scopes_edit),
        )
        for row_index, (label, field) in enumerate(rows):
            label.setWordWrap(True)
            grid.addWidget(label, row_index, 0)
            grid.addWidget(field, row_index, 1)
        card.body.addLayout(grid)

        self.connector_scopes_hint = QLabel()
        self.connector_scopes_hint.setObjectName("muted")
        self.connector_scopes_hint.setWordWrap(True)
        self.connector_redirect_hint = QLabel()
        self.connector_redirect_hint.setObjectName("muted")
        self.connector_redirect_hint.setWordWrap(True)
        card.body.addWidget(self.connector_scopes_hint)
        card.body.addWidget(self.connector_redirect_hint)

        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.connector_save_button = QPushButton()
        self.connector_save_button.setObjectName("secondaryButton")
        self.connector_save_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.connector_save_button.setIcon(make_icon("check-circle", COLORS["text"], 15))
        self.connector_save_button.clicked.connect(self._on_save_connector)
        self.connector_login_button = QPushButton()
        self.connector_login_button.setObjectName("primaryButton")
        self.connector_login_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.connector_login_button.setIcon(make_icon("external", "#FFFFFF", 15))
        self.connector_login_button.clicked.connect(self._on_connector_login)
        self.connector_cancel_button = QPushButton()
        self.connector_cancel_button.setObjectName("secondaryButton")
        self.connector_cancel_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.connector_cancel_button.setVisible(False)
        self.connector_cancel_button.clicked.connect(self._on_cancel_connector_login)
        actions.addWidget(self.connector_save_button)
        actions.addWidget(self.connector_login_button)
        actions.addWidget(self.connector_cancel_button)
        actions.addStretch(1)
        self.connector_check_button = QPushButton()
        self.connector_check_button.setObjectName("secondaryButton")
        self.connector_check_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.connector_check_button.setIcon(make_icon("shield", COLORS["text"], 15))
        self.connector_check_button.clicked.connect(self._on_connector_check)
        self.connector_disconnect_button = QPushButton()
        self.connector_disconnect_button.setObjectName("dangerGhostButton")
        self.connector_disconnect_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.connector_disconnect_button.clicked.connect(self._on_connector_disconnect)
        actions.addWidget(self.connector_check_button)
        actions.addWidget(self.connector_disconnect_button)
        card.body.addLayout(actions)

        self.connector_message = QLabel()
        self.connector_message.setObjectName("feedbackError")
        self.connector_message.setWordWrap(True)
        self.connector_message.setVisible(False)
        self.connector_message.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        card.body.addWidget(self.connector_message)

        self.connector_note = QLabel()
        self.connector_note.setObjectName("muted")
        self.connector_note.setWordWrap(True)
        card.body.addWidget(self.connector_note)
        layout.addWidget(card)

    def _clear_connector_message(self) -> None:
        self.connector_message.setText("")
        self.connector_message.setVisible(False)

    def _show_connector_message(self, text: str, kind: str = "feedbackSuccess") -> None:
        if not text:
            self._clear_connector_message()
            return
        self.connector_message.setObjectName(kind)
        repolish(self.connector_message)
        self.connector_message.setText(text)
        self.connector_message.setVisible(True)

    def _render_connector_card(self) -> None:
        tr = self.tr
        translator = self.ctx.translator
        status = self.ctx.connector.get_status()

        self.connector_title.setText(tr("settings.connector.title"))
        self.connector_subtitle.setText(tr("settings.connector.subtitle"))
        self.connector_note.setText(tr("settings.connector.note"))
        self.connector_client_key_label.setText(tr("settings.connector.client_key"))
        self.connector_client_secret_label.setText(tr("settings.connector.client_secret"))
        self.connector_redirect_label.setText(tr("settings.connector.redirect_uri"))
        self.connector_scopes_label.setText(tr("settings.connector.scopes"))
        self.connector_scopes_hint.setText(tr("settings.connector.scopes_hint"))
        self.connector_redirect_hint.setText(tr("settings.connector.redirect_hint"))
        self.connector_save_button.setText(tr("settings.connector.save"))
        self.connector_login_button.setText(tr("settings.connector.login"))
        self.connector_cancel_button.setText(tr("settings.connector.cancel_login"))
        self.connector_check_button.setText(tr("settings.connector.check"))
        self.connector_disconnect_button.setText(tr("settings.connector.disconnect"))

        # Never render a stored secret back into the input.
        self.connector_client_key_edit.setText(status.client_key or "")
        self.connector_redirect_uri_edit.setText(
            status.redirect_uri or DEFAULT_OFFICIAL_REDIRECT_URI
        )
        scopes_text = ",".join(status.scopes) if status.scopes else DEFAULT_OFFICIAL_SCOPES
        self.connector_scopes_edit.setText(scopes_text)
        self.connector_client_secret_edit.clear()
        self.connector_client_secret_edit.setPlaceholderText(
            tr("settings.connector.secret_saved_placeholder")
            if status.has_client_secret
            else tr("settings.connector.secret_placeholder")
        )

        variant_by_state = {
            "not_configured": "neutral",
            "not_connected": "warning",
            "connected": "success",
            "expired": "danger",
        }
        state_key = status.state if status.state in variant_by_state else "not_configured"
        self.connector_status_badge.set(
            tr(f"connector.state.{state_key}"), variant_by_state[state_key]
        )

        lines: list[str] = []
        if self._connector_busy:
            lines.append(tr("settings.connector.hint.busy"))
        elif self._connector_waiting:
            lines.append(
                tr(
                    "settings.connector.hint.waiting",
                    redirect=self.connector_redirect_uri_edit.text().strip(),
                )
            )
        elif state_key == "not_configured":
            lines.append(tr("settings.connector.hint.not_configured"))
        elif state_key == "not_connected":
            lines.append(tr("settings.connector.hint.not_connected"))
        elif state_key == "expired":
            lines.append(tr("settings.connector.hint.expired"))
        else:
            account = (
                status.display_name
                or (f"@{status.username}" if status.username else None)
                or tr("settings.connector.account_unknown")
            )
            lines.append(tr("settings.connector.connected_as", account=account))
            granted = (
                ", ".join(status.granted_scopes)
                if status.granted_scopes
                else tr("settings.connector.no_scopes")
            )
            lines.append(tr("settings.connector.granted_scopes", scopes=granted))
            if status.expires_at is not None:
                lines.append(
                    tr("settings.connector.expires_at", time=format_datetime(status.expires_at))
                )
            if status.verified_at is not None:
                lines.append(
                    tr("settings.connector.verified_at", time=format_datetime(status.verified_at))
                )
        if status.last_error and not self._connector_busy and not self._connector_waiting:
            lines.append(connector_error_text(translator, status.last_error))
        self.connector_status_label.setText("\n".join(lines))

        idle = not self._connector_busy and not self._connector_waiting
        has_session = state_key in ("connected", "expired")
        self.connector_save_button.setEnabled(idle)
        self.connector_login_button.setEnabled(status.configured and idle)
        self.connector_login_button.setToolTip(
            "" if status.configured else tr("settings.connector.hint.not_configured")
        )
        self.connector_cancel_button.setVisible(self._connector_waiting)
        self.connector_cancel_button.setEnabled(self._connector_waiting)
        self.connector_check_button.setEnabled(status.configured and has_session and idle)
        self.connector_disconnect_button.setEnabled(status.configured and has_session and idle)
        for field in (
            self.connector_client_key_edit,
            self.connector_client_secret_edit,
            self.connector_redirect_uri_edit,
            self.connector_scopes_edit,
        ):
            field.setEnabled(idle)

    # -------------------------------------------------- connector handlers
    def _save_connector_fields(self) -> bool:
        try:
            self.ctx.connector.save_config(
                client_key=self.connector_client_key_edit.text(),
                client_secret=self.connector_client_secret_edit.text() or None,
                redirect_uri=self.connector_redirect_uri_edit.text(),
                scopes=self.connector_scopes_edit.text(),
            )
        except ConnectorError as exc:
            self._show_connector_message(
                connector_error_text(self.ctx.translator, exc.code), "feedbackError"
            )
            return False
        self.connector_client_secret_edit.clear()
        return True

    def _on_save_connector(self) -> None:
        if self._connector_busy or self._connector_waiting:
            return
        if not self._save_connector_fields():
            return
        self.refresh()
        self._show_connector_message(self.tr("settings.connector.saved"), "feedbackSuccess")

    def _on_connector_login(self) -> None:
        if self._connector_busy or self._connector_waiting:
            return
        if not self._save_connector_fields():
            return
        try:
            auth_url = self.ctx.connector.start_oauth()
        except ConnectorError as exc:
            self.refresh()
            self._show_connector_message(
                connector_error_text(self.ctx.translator, exc.code), "feedbackError"
            )
            return
        status = self.ctx.connector.get_status()
        server = OAuthLoopbackServer(self)
        server.callback_received.connect(self._on_connector_callback)
        try:
            listening = server.start(status.redirect_uri)
        except (ValueError, OSError):
            listening = False
        if not listening:
            server.deleteLater()
            self.refresh()
            self._show_connector_message(
                connector_error_text(self.ctx.translator, "listen_failed"), "feedbackError"
            )
            return
        self._oauth_server = server
        self._connector_waiting = True
        self._connector_timeout.start()
        self.refresh()
        QDesktopServices.openUrl(QUrl(auth_url))

    def _on_cancel_connector_login(self) -> None:
        if not self._connector_waiting:
            return
        self._connector_timeout.stop()
        self._stop_oauth_server(abort_pending=True)
        self._connector_waiting = False
        self.refresh()
        self._show_connector_message(self.tr("settings.connector.login_cancelled"), "muted")

    def _on_connector_timeout(self) -> None:
        if not self._connector_waiting:
            return
        self._connector_timeout.stop()
        self._stop_oauth_server(abort_pending=True)
        self._connector_waiting = False
        self.refresh()
        self._show_connector_message(
            connector_error_text(self.ctx.translator, "login_timeout"), "feedbackError"
        )

    def _on_connector_callback(self, code: str, state: str, error: str) -> None:
        if not self._connector_waiting:
            return
        self._connector_timeout.stop()
        self._stop_oauth_server(abort_pending=False)
        self._connector_waiting = False
        if error or not code:
            self.refresh()
            code_error = (
                "oauth_denied"
                if (error or "").strip().lower() in {"access_denied", "user_denied"}
                else "oauth_error"
            )
            self._show_connector_message(
                connector_error_text(self.ctx.translator, code_error), "feedbackError"
            )
            return
        captured_code, captured_state = code, state
        self._start_connector_task(
            lambda: self.ctx.connector.complete_oauth(captured_code, captured_state),
            self._on_login_task_success,
        )

    def _on_connector_check(self) -> None:
        if self._connector_busy or self._connector_waiting:
            return
        self._start_connector_task(self.ctx.connector.check_connection, self._on_check_task_success)

    def _on_connector_disconnect(self) -> None:
        if self._connector_busy or self._connector_waiting:
            return
        self._start_connector_task(self.ctx.connector.disconnect, self._on_disconnect_task_success)

    def _start_connector_task(self, fn, on_success) -> None:
        self._connector_busy = True
        self._clear_connector_message()
        self._render_connector_card()
        worker = _ConnectorTask(fn, self)

        def handle_success(result) -> None:
            self._connector_busy = False
            self.refresh()
            on_success(result)

        def handle_failed(code: str) -> None:
            self._connector_busy = False
            self.refresh()
            self._show_connector_message(
                connector_error_text(self.ctx.translator, code), "feedbackError"
            )

        worker.succeeded.connect(handle_success)
        worker.failed.connect(handle_failed)
        worker.finished.connect(self._on_connector_worker_finished)
        self._connector_worker = worker
        worker.start()

    def _on_connector_worker_finished(self) -> None:
        worker = self.sender()
        if worker is self._connector_worker:
            self._connector_worker = None
        if isinstance(worker, _ConnectorTask):
            worker.deleteLater()

    def _on_login_task_success(self, status) -> None:
        account = status.display_name or (
            f"@{status.username}" if status.username else None
        )
        message = self.tr("settings.connector.login_success")
        if account:
            message = f"{message} {self.tr('settings.connector.connected_as', account=account)}"
        self._show_connector_message(message, "feedbackSuccess")

    def _on_check_task_success(self, status) -> None:
        if status.last_error:
            self._show_connector_message(
                connector_error_text(self.ctx.translator, status.last_error), "feedbackError"
            )
        else:
            self._show_connector_message(
                self.tr("settings.connector.check_ok"), "feedbackSuccess"
            )

    def _on_disconnect_task_success(self, result) -> None:
        if result.error_code:
            self._show_connector_message(
                self.tr(
                    "settings.connector.disconnected_revoke_failed",
                    error=connector_error_text(self.ctx.translator, result.error_code),
                ),
                "feedbackError",
            )
        else:
            self._show_connector_message(
                self.tr("settings.connector.disconnected"), "feedbackSuccess"
            )

    def _stop_oauth_server(self, *, abort_pending: bool = True) -> None:
        server = self._oauth_server
        self._oauth_server = None
        if server is None:
            return
        try:
            server.stop(abort_pending=abort_pending)
        except Exception:
            logger.exception("Failed to stop OAuth loopback server")
        if abort_pending:
            server.deleteLater()
        else:
            # Let the success page flush to the browser before deleting the server.
            QTimer.singleShot(500, server.deleteLater)

    def shutdown(self) -> None:
        """Cancel any pending sign-in and wait for a network task to finish."""
        self._connector_timeout.stop()
        self._stop_oauth_server(abort_pending=True)
        worker = self._connector_worker
        if worker is not None and worker.isRunning():
            worker.wait(5000)

    # ------------------------------------------------------ backup & restore
    def _build_backup_card(self, layout: QVBoxLayout) -> None:
        card = Card()
        self.backup_card = card
        self.backup_title = QLabel()
        self.backup_title.setObjectName("cardTitle")
        self.backup_title.setWordWrap(True)
        self.backup_subtitle = QLabel()
        self.backup_subtitle.setObjectName("cardSubtitle")
        self.backup_subtitle.setWordWrap(True)
        card.body.addWidget(self.backup_title)
        card.body.addWidget(self.backup_subtitle)

        create_row = QHBoxLayout()
        create_row.setSpacing(8)
        self.backup_create_button = QPushButton()
        self.backup_create_button.setObjectName("secondaryButton")
        self.backup_create_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.backup_create_button.setIcon(make_icon("shield", COLORS["text"], 15))
        self.backup_create_button.clicked.connect(self._on_create_backup)
        create_row.addWidget(self.backup_create_button)
        create_row.addStretch(1)
        card.body.addLayout(create_row)

        self.backup_location_label = QLabel()
        self.backup_location_label.setObjectName("muted")
        self.backup_location_label.setWordWrap(True)
        self.backup_location_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        card.body.addWidget(self.backup_location_label)

        self.backups_table = DataTable()
        self.backups_table.setMinimumHeight(140)
        self.backups_table.setMaximumHeight(210)
        self.backups_table.itemSelectionChanged.connect(self._on_backup_selection_changed)
        card.body.addWidget(self.backups_table)

        self.backup_empty = QLabel()
        self.backup_empty.setObjectName("muted")
        self.backup_empty.setWordWrap(True)
        card.body.addWidget(self.backup_empty)

        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.backup_restore_button = QPushButton()
        self.backup_restore_button.setObjectName("secondaryButton")
        self.backup_restore_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.backup_restore_button.setEnabled(False)
        self.backup_restore_button.clicked.connect(self._on_restore_backup)
        self.backup_delete_button = QPushButton()
        self.backup_delete_button.setObjectName("dangerGhostButton")
        self.backup_delete_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.backup_delete_button.setEnabled(False)
        self.backup_delete_button.clicked.connect(self._on_delete_backup)
        actions.addWidget(self.backup_restore_button)
        actions.addWidget(self.backup_delete_button)
        actions.addStretch(1)
        card.body.addLayout(actions)

        self.backup_message = QLabel()
        self.backup_message.setObjectName("feedbackSuccess")
        self.backup_message.setWordWrap(True)
        self.backup_message.setVisible(False)
        self.backup_message.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        card.body.addWidget(self.backup_message)

        self.backup_note = QLabel()
        self.backup_note.setObjectName("muted")
        self.backup_note.setWordWrap(True)
        card.body.addWidget(self.backup_note)
        layout.addWidget(card)

    def _clear_backup_message(self) -> None:
        self.backup_message.setText("")
        self.backup_message.setVisible(False)

    def _set_backup_message(self, text: str, kind: str = "feedbackSuccess") -> None:
        if not text:
            self._clear_backup_message()
            return
        self.backup_message.setObjectName(kind)
        repolish(self.backup_message)
        self.backup_message.setText(text)
        self.backup_message.setVisible(True)

    def _render_backup_card(self) -> None:
        tr = self.tr
        self.backup_title.setText(tr("settings.backup.title"))
        self.backup_subtitle.setText(tr("settings.backup.subtitle"))
        self.backup_create_button.setText(tr("settings.backup.create"))
        self.backup_restore_button.setText(tr("settings.backup.restore"))
        self.backup_delete_button.setText(tr("settings.backup.delete"))
        self.backup_note.setText(tr("settings.backup.note"))

        self._backups = self.ctx.backups.list_backups()
        table = self.backups_table
        table.blockSignals(True)
        table.set_headers(
            [
                tr("settings.backup.col.name"),
                tr("settings.backup.col.date"),
                tr("settings.backup.col.size"),
            ]
        )
        table.setup_columns(stretch=0, contents=[0, 1, 2])
        table.clearSelection()
        has_backups = bool(self._backups)
        table.setVisible(has_backups)
        self.backup_empty.setVisible(not has_backups)
        self.backup_empty.setText(tr("settings.backup.empty"))
        self.backup_location_label.setText(
            tr(
                "settings.backup.location",
                path=str(self.ctx.paths.backup_dir),
                count=len(self._backups),
            )
        )
        if has_backups:
            table.setRowCount(len(self._backups))
            for row_index, backup in enumerate(self._backups):
                size_kb = max(1, (backup.size_bytes + 1023) // 1024)
                table.setItem(row_index, 0, table.make_item(backup.name))
                table.setItem(row_index, 1, table.make_item(format_datetime(backup.created_at)))
                table.setItem(
                    row_index,
                    2,
                    table.make_item(tr("settings.backup.size_kb", size=size_kb)),
                )
        else:
            table.setRowCount(0)
        table.blockSignals(False)
        self.backup_restore_button.setEnabled(False)
        self.backup_delete_button.setEnabled(False)

    def _selected_backup(self) -> BackupInfo | None:
        selected = self.backups_table.selectionModel().selectedRows()
        if not selected:
            return None
        row_index = selected[0].row()
        if 0 <= row_index < len(self._backups):
            return self._backups[row_index]
        return None

    def _on_backup_selection_changed(self) -> None:
        has_selection = self._selected_backup() is not None
        self.backup_restore_button.setEnabled(has_selection)
        self.backup_delete_button.setEnabled(has_selection)

    def _on_create_backup(self) -> None:
        try:
            info = self.ctx.backups.create_backup()
        except BackupError as exc:
            self._render_backup_card()
            self._set_backup_message(
                backup_error_text(self.ctx.translator, exc.code), "feedbackError"
            )
            return
        self._render_backup_card()
        self._set_backup_message(
            self.tr("settings.backup.created", name=info.name), "feedbackSuccess"
        )

    def _on_restore_backup(self) -> None:
        backup = self._selected_backup()
        if backup is None:
            return
        translator = self.ctx.translator
        confirmed = ask_confirmation(
            self,
            translator,
            title=self.tr("dialog.confirm_restore.title"),
            message=self.tr("dialog.confirm_restore.message", name=backup.name),
            confirm_label=self.tr("dialog.confirm_restore.confirm"),
            danger=True,
        )
        if not confirmed:
            return
        try:
            result = self.ctx.backups.restore_backup(backup.name)
        except BackupError as exc:
            self._render_backup_card()
            self._set_backup_message(backup_error_text(translator, exc.code), "feedbackError")
            return
        # Refresh every page against the restored database; this page too.
        self.data_restored.emit()
        self.refresh()
        self._set_backup_message(
            self.tr(
                "settings.backup.restored",
                name=result.restored_from,
                safety=result.pre_restore_backup or "—",
            ),
            "feedbackSuccess",
        )

    def _on_delete_backup(self) -> None:
        backup = self._selected_backup()
        if backup is None:
            return
        translator = self.ctx.translator
        confirmed = ask_confirmation(
            self,
            translator,
            title=self.tr("dialog.confirm_delete.title"),
            message=self.tr("dialog.confirm_delete.message", name=backup.name),
            confirm_label=self.tr("dialog.confirm_delete.confirm"),
            danger=True,
        )
        if not confirmed:
            return
        try:
            self.ctx.backups.delete_backup(backup.name)
        except BackupError as exc:
            self._render_backup_card()
            self._set_backup_message(backup_error_text(translator, exc.code), "feedbackError")
            return
        self._render_backup_card()
        self._set_backup_message(
            self.tr("settings.backup.deleted", name=backup.name), "feedbackSuccess"
        )

    # ---------------------------------------------------------------- export
    def _build_export_card(self, layout: QVBoxLayout) -> None:
        card = Card()
        self.export_card = card
        self.export_title = QLabel()
        self.export_title.setObjectName("cardTitle")
        self.export_title.setWordWrap(True)
        self.export_subtitle = QLabel()
        self.export_subtitle.setObjectName("cardSubtitle")
        self.export_subtitle.setWordWrap(True)
        card.body.addWidget(self.export_title)
        card.body.addWidget(self.export_subtitle)

        controls = QHBoxLayout()
        controls.setSpacing(8)
        self.export_format_label = QLabel()
        self.export_format_label.setObjectName("fieldLabel")
        self.export_format_combo = QComboBox()
        self.export_format_combo.addItem("CSV", "csv")
        self.export_format_combo.addItem("JSON", "json")
        self.export_format_combo.setMinimumWidth(110)
        self.export_accounts_button = QPushButton()
        self.export_accounts_button.setObjectName("secondaryButton")
        self.export_accounts_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.export_accounts_button.clicked.connect(self._on_export_accounts)
        self.export_operations_button = QPushButton()
        self.export_operations_button.setObjectName("secondaryButton")
        self.export_operations_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.export_operations_button.clicked.connect(self._on_export_operations)
        self.export_all_button = QPushButton()
        self.export_all_button.setObjectName("secondaryButton")
        self.export_all_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.export_all_button.clicked.connect(self._on_export_all)
        controls.addWidget(self.export_format_label)
        controls.addWidget(self.export_format_combo)
        controls.addWidget(self.export_accounts_button)
        controls.addWidget(self.export_operations_button)
        controls.addWidget(self.export_all_button)
        controls.addStretch(1)
        card.body.addLayout(controls)

        open_row = QHBoxLayout()
        open_row.setSpacing(8)
        self.open_exports_button = QPushButton()
        self.open_exports_button.setObjectName("secondaryButton")
        self.open_exports_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.open_exports_button.setIcon(make_icon("folder", COLORS["text"], 15))
        self.open_exports_button.clicked.connect(self._open_exports_folder)
        open_row.addWidget(self.open_exports_button)
        open_row.addStretch(1)
        card.body.addLayout(open_row)

        self.export_message = QLabel()
        self.export_message.setObjectName("feedbackSuccess")
        self.export_message.setWordWrap(True)
        self.export_message.setVisible(False)
        self.export_message.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        card.body.addWidget(self.export_message)

        self.export_location_label = QLabel()
        self.export_location_label.setObjectName("muted")
        self.export_location_label.setWordWrap(True)
        self.export_location_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        card.body.addWidget(self.export_location_label)

        self.export_note = QLabel()
        self.export_note.setObjectName("muted")
        self.export_note.setWordWrap(True)
        card.body.addWidget(self.export_note)
        layout.addWidget(card)

    def _clear_export_message(self) -> None:
        self.export_message.setText("")
        self.export_message.setVisible(False)

    def _set_export_message(self, text: str, kind: str = "feedbackSuccess") -> None:
        if not text:
            self._clear_export_message()
            return
        self.export_message.setObjectName(kind)
        repolish(self.export_message)
        self.export_message.setText(text)
        self.export_message.setVisible(True)

    def _render_export_card(self) -> None:
        tr = self.tr
        self.export_title.setText(tr("settings.export.title"))
        self.export_subtitle.setText(tr("settings.export.subtitle"))
        self.export_format_label.setText(tr("settings.export.format"))
        self.export_accounts_button.setText(tr("settings.export.accounts"))
        self.export_operations_button.setText(tr("settings.export.operations"))
        self.export_all_button.setText(tr("settings.export.all"))
        self.open_exports_button.setText(tr("settings.export.open_folder"))
        self.export_location_label.setText(
            tr("settings.export.location", path=str(self.ctx.paths.exports_dir))
        )
        self.export_note.setText(tr("settings.export.note"))

    def _export_and_report(self, kind: str) -> None:
        fmt = self.export_format_combo.currentData() or "csv"
        try:
            if kind == "accounts":
                result = self.ctx.exports.export_accounts(fmt)
            elif kind == "operations":
                result = self.ctx.exports.export_operations(fmt)
            else:
                result = self.ctx.exports.export_all_json()
        except ExportError as exc:
            self._set_export_message(
                export_error_text(self.ctx.translator, exc.code), "feedbackError"
            )
            return
        self._set_export_message(
            self.tr(
                "settings.export.done",
                kind=self.tr(f"settings.export.kind.{result.kind}"),
                count=result.record_count,
                path=str(result.path),
            ),
            "feedbackSuccess",
        )

    def _on_export_accounts(self) -> None:
        self._export_and_report("accounts")

    def _on_export_operations(self) -> None:
        self._export_and_report("operations")

    def _on_export_all(self) -> None:
        self._export_and_report("all")

    def _open_exports_folder(self) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.ctx.paths.exports_dir)))

    # ---------------------------------------------------------------- data
    def refresh(self) -> None:
        tr = self.tr
        self._syncing = True
        try:
            self._clear_connector_message()
            self._clear_backup_message()
            self._clear_export_message()
            # Language card
            self.lang_title.setText(tr("settings.language.title"))
            self.lang_subtitle.setText(tr("settings.language.subtitle"))
            self.lang_field.setText(tr("settings.language.label"))
            self.lang_combo.setItemText(0, tr("settings.language.ar"))
            self.lang_combo.setItemText(1, tr("settings.language.en"))
            self.lang_combo.setCurrentIndex(0 if self.ctx.translator.language == "ar" else 1)

            # Search defaults card
            self.search_title.setText(tr("settings.search.title"))
            self.search_subtitle.setText(tr("settings.search.subtitle"))
            self.saved_label.setText("")
            defaults = self.ctx.settings.get_search_defaults()
            self.country_field.setText(tr("settings.search.country"))
            self.country_value.setText(
                tr("option.country.all") if defaults.country == OPTION_ALL else defaults.country
            )
            self.field_field.setText(tr("settings.search.field"))
            self.field_value.setText(
                tr("option.field.all") if defaults.field == OPTION_ALL else defaults.field
            )
            self.languages_field.setText(tr("settings.search.languages"))
            self.languages_value.setText(
                search_languages_label(self.ctx.translator, defaults.languages)
            )
            self.target_field.setText(tr("settings.search.target_type"))
            self.target_combo.setItemText(0, tr("option.account_type.personal"))
            self.target_combo.setItemText(1, tr("option.account_type.business"))
            self.target_combo.setItemText(2, tr("option.account_type.any"))
            target_index = self.target_combo.findData(defaults.target_account_type)
            self.target_combo.setCurrentIndex(target_index if target_index >= 0 else 0)
            self.dedupe_check.setText(tr("settings.search.dedupe"))
            self.dedupe_check.setChecked(defaults.deduplicate)

            # Keywords card static labels
            self.keywords_title.setText(tr("settings.keywords.title"))
            self.keywords_subtitle.setText(tr("settings.keywords.subtitle"))
            self.keyword_input.setPlaceholderText(tr("settings.keywords.placeholder"))
            self.keyword_lang_combo.setItemText(0, tr("option.auto"))
            self.keyword_lang_combo.setItemText(1, tr("option.language.ar"))
            self.keyword_lang_combo.setItemText(2, tr("option.language.en"))
            self.add_keyword_button.setText(tr("settings.keywords.add"))
            self._set_input_invalid(False)
            self._hide_keyword_feedback()

            # Provider card static labels
            self.provider_title.setText(tr("settings.provider.title"))
            self.provider_subtitle.setText(tr("settings.provider.subtitle"))
            self.provider_note.setText(tr("settings.provider.follow_note"))
            self.provider_empty.setText(tr("settings.provider.empty"))

            # Database card static labels
            self.db_title.setText(tr("settings.database.title"))
            self.db_subtitle.setText(tr("settings.database.subtitle"))
            self.db_path_caption.setText(tr("settings.database.path"))
            self.db_path_value.setText(str(self.ctx.paths.db_path))
            self.open_folder_button.setText(tr("settings.database.open_folder"))
            self.db_note.setText(tr("settings.database.backup_note"))
        finally:
            self._syncing = False

        self._render_keywords()
        self._render_provider()
        self._render_connector_card()
        self._render_backup_card()
        self._render_export_card()

    def retranslate(self) -> None:
        self.refresh()

    # ------------------------------------------------------- keyword table
    def _render_keywords(self) -> None:
        tr = self.tr
        self._keywords = self.ctx.keywords.list_keywords()
        self._keyword_checkboxes = {}
        self._keyword_delete_buttons = {}
        self._keyword_rows = {}

        table = self.keywords_table
        table.set_headers(
            [
                tr("settings.keywords.col.keyword"),
                tr("settings.keywords.col.language"),
                tr("settings.keywords.col.enabled"),
                tr("settings.keywords.col.actions"),
            ]
        )
        table.setup_columns(contents=[1, 2, 3])
        table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)

        has_keywords = bool(self._keywords)
        table.setVisible(has_keywords)
        self.keywords_empty.setVisible(not has_keywords)
        self.keywords_empty.setText(tr("settings.keywords.empty"))
        if not has_keywords:
            table.setRowCount(0)
            return

        table.setRowCount(len(self._keywords))
        for row_index, keyword in enumerate(self._keywords):
            self._keyword_rows[keyword.id] = row_index

            item = table.make_item(keyword.keyword)
            item.setForeground(QColor("#0F172A" if keyword.enabled else "#94A3B8"))
            table.setItem(row_index, 0, item)
            table.setItem(row_index, 1, table.make_item(tr(f"option.language.{keyword.language}")))

            enabled_cell = QWidget()
            enabled_layout = QHBoxLayout(enabled_cell)
            enabled_layout.setContentsMargins(0, 0, 0, 0)
            enabled_layout.setSpacing(0)
            checkbox = QCheckBox()
            checkbox.setChecked(keyword.enabled)
            checkbox.setToolTip(tr("settings.keywords.toggle_tooltip"))
            checkbox.setCursor(Qt.CursorShape.PointingHandCursor)
            checkbox.toggled.connect(lambda checked, kid=keyword.id: self._on_toggle_keyword(kid, checked))
            enabled_layout.addStretch(1)
            enabled_layout.addWidget(checkbox)
            enabled_layout.addStretch(1)
            table.setCellWidget(row_index, 2, enabled_cell)
            self._keyword_checkboxes[keyword.id] = checkbox

            action_cell = QWidget()
            action_layout = QHBoxLayout(action_cell)
            action_layout.setContentsMargins(6, 4, 6, 4)
            action_layout.setSpacing(0)
            delete_button = QPushButton(tr("settings.keywords.delete"))
            delete_button.setObjectName("dangerGhostButton")
            delete_button.setCursor(Qt.CursorShape.PointingHandCursor)
            delete_button.clicked.connect(lambda _checked=False, kid=keyword.id: self._on_delete_keyword(kid))
            action_layout.addStretch(1)
            action_layout.addWidget(delete_button)
            action_layout.addStretch(1)
            table.setCellWidget(row_index, 3, action_cell)
            self._keyword_delete_buttons[keyword.id] = delete_button

            table.setRowHeight(row_index, 44)

    # ------------------------------------------------------ provider rows
    def _render_provider(self) -> None:
        tr = self.tr
        clear_layout(self.provider_rows_layout)
        capabilities: list[CapabilityInfo] = self.ctx.providers.list_capabilities()
        has_capabilities = bool(capabilities)
        self.provider_rows.setVisible(has_capabilities)
        self.provider_empty.setVisible(not has_capabilities)
        if not has_capabilities:
            return
        for capability in capabilities:
            row = QWidget()
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(0, 0, 0, 0)
            row_layout.setSpacing(10)
            name_key = f"capability.{capability.capability_name}"
            name = tr(name_key)
            if name == name_key:
                name = tr("capability.unknown")
            chip = IconChip(
                _CAPABILITY_ICONS.get(capability.capability_name, "shield"),
                COLORS["success"] if capability.is_supported else COLORS["slate"],
                size=30,
                icon_size=15,
            )
            label = QLabel(name)
            label.setWordWrap(True)
            if capability.notes:
                label.setToolTip(capability.notes)
            auth_badge = Badge(
                tr(f"auth.{capability.authorization_status}"),
                auth_variant(capability.authorization_status),
            )
            support_badge = Badge()
            if capability.is_supported:
                support_badge.set(tr("common.supported"), "success")
            else:
                support_badge.set(tr("common.unsupported"), "purple")
            row_layout.addWidget(chip)
            row_layout.addWidget(label, 1)
            row_layout.addWidget(auth_badge)
            row_layout.addWidget(support_badge)
            self.provider_rows_layout.addWidget(row)

    # ------------------------------------------------------------ handlers
    def _on_language_changed(self, index: int) -> None:
        if self._syncing:
            return
        language = self.lang_combo.itemData(index)
        if language not in SUPPORTED_LANGUAGES or language == self.ctx.translator.language:
            return
        self.ctx.settings.set_language(language)
        self.ctx.translator.set_language(language)

    def _on_target_changed(self, index: int) -> None:
        if self._syncing:
            return
        value = self.target_combo.itemData(index)
        if not value:
            return
        self.ctx.settings.set_target_account_type(value)
        self.saved_label.setText(self.tr("common.saved"))

    def _on_dedupe_toggled(self, checked: bool) -> None:
        if self._syncing:
            return
        self.ctx.settings.set_search_deduplicate(checked)
        self.saved_label.setText(self.tr("common.saved"))

    def _on_keyword_text_changed(self, _text: str) -> None:
        if self.keyword_input.property("invalid") == "true":
            self._set_input_invalid(False)
        self._hide_keyword_feedback()

    def _on_add_keyword(self) -> None:
        tr = self.tr
        language = self.keyword_lang_combo.currentData() or None
        try:
            self.ctx.keywords.add_keyword(self.keyword_input.text(), language)
        except DuplicateKeywordError:
            self._set_input_invalid(True)
            self._set_keyword_feedback(tr("settings.keywords.error.duplicate"), error=True)
            return
        except InvalidKeywordError:
            self._set_input_invalid(True)
            self._set_keyword_feedback(tr("settings.keywords.error.empty"), error=True)
            return
        self._set_input_invalid(False)
        self.keyword_input.clear()
        self._render_keywords()
        self._set_keyword_feedback(tr("settings.keywords.status.added"), error=False)

    def _on_toggle_keyword(self, keyword_id: int, checked: bool) -> None:
        if self._syncing:
            return
        try:
            updated = self.ctx.keywords.set_enabled(keyword_id, checked)
        except KeywordNotFoundError:
            self._set_keyword_feedback(self.tr("settings.keywords.error.not_found"), error=True)
            self._render_keywords()
            return
        row_index = self._keyword_rows.get(keyword_id)
        if row_index is not None:
            item = self.keywords_table.item(row_index, 0)
            if item is not None:
                item.setForeground(QColor("#0F172A" if updated.enabled else "#94A3B8"))

    def _on_delete_keyword(self, keyword_id: int) -> None:
        try:
            self.ctx.keywords.delete_keyword(keyword_id)
        except KeywordNotFoundError:
            pass
        self._render_keywords()
        self._set_keyword_feedback(self.tr("settings.keywords.status.deleted"), error=False)

    def _open_data_folder(self) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.ctx.paths.data_dir)))

    # ------------------------------------------------------------- helpers
    def _set_input_invalid(self, invalid: bool) -> None:
        self.keyword_input.setProperty("invalid", "true" if invalid else "false")
        repolish(self.keyword_input)

    def _hide_keyword_feedback(self) -> None:
        self.keyword_feedback.setText("")
        self.keyword_feedback.setVisible(False)

    def _set_keyword_feedback(self, text: str, *, error: bool) -> None:
        self.keyword_feedback.setObjectName("feedbackError" if error else "feedbackSuccess")
        repolish(self.keyword_feedback)
        self.keyword_feedback.setText(text)
        self.keyword_feedback.setVisible(bool(text))
