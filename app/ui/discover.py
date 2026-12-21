"""Discover Accounts page: run discovery on authorized sources and browse results.

The search runs in a background ``QThread`` (UI never freezes), can be stopped
mid-run, and only ever reads from sources that declare a verified
``discover_accounts`` capability. Results, scores and classifications shown in
the table come straight from SQLite.
"""

from __future__ import annotations

import logging
import math
import threading
from pathlib import Path

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from app.constants import OPTION_ALL, SearchRunStatus, SettingKey
from app.context import AppContext
from app.core.operation_manager import OperationError
from app.core.search_manager import SearchCriteria, SearchManager, SearchProgress, SearchRunSummary
from app.database.models import utcnow
from app.services.account_service import DiscoveredAccountRow, DiscoveredPage
from app.services.provider_service import DataSourceInfo
from app.services.settings_service import SearchDefaults
from app.ui.base_page import BasePage, make_scroll_layout
from app.ui.dialogs import ask_unfollow_reason
from app.ui.formatting import (
    account_type_label,
    auth_variant,
    classification_variant,
    format_count,
    format_datetime,
    format_score,
    ltr_text,
    operation_error_text,
    or_placeholder,
    provider_error_text,
    search_languages_label,
    source_display_name,
    source_type_label,
)
from app.ui.icons import make_icon
from app.ui.theme import COLORS
from app.ui.widgets import (
    Badge,
    Banner,
    Card,
    DataTable,
    EmptyState,
    badge_cell,
    clear_layout,
    repolish,
)

logger = logging.getLogger(__name__)

PAGE_SIZE = 50

_SEARCH_FIELDS: tuple[tuple[str, int, int], ...] = (
    ("country", 0, 0),
    ("target_type", 0, 2),
    ("field", 1, 0),
    ("languages", 1, 2),
    ("dedupe", 2, 0),
    ("source_rule", 2, 2),
)

_CLASSIFICATION_FILTERS: tuple[str | None, ...] = (None, "high", "medium", "low", "unsuitable")

_RESULT_HEADER_KEYS: tuple[str, ...] = (
    "discover.results.col.username",
    "discover.results.col.display_name",
    "discover.results.col.account_type",
    "discover.results.col.followers",
    "discover.results.col.score",
    "discover.results.col.classification",
    "discover.results.col.source",
    "discover.results.col.actions",
)

_SOURCE_HEADER_KEYS: tuple[str, ...] = (
    "discover.sources.col.name",
    "discover.sources.col.type",
    "discover.sources.col.enabled",
    "discover.sources.col.auth",
    "discover.sources.col.last_checked",
    "discover.sources.col.last_error",
)


class SearchWorker(QThread):
    """Runs :meth:`SearchManager.run` off the UI thread."""

    progress = Signal(object)
    run_finished = Signal(object)

    def __init__(
        self,
        manager: SearchManager,
        criteria: SearchCriteria,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._manager = manager
        self._criteria = criteria
        self._cancel_event = threading.Event()

    def cancel(self) -> None:
        self._cancel_event.set()

    def run(self) -> None:  # noqa: D401 - QThread entry point
        try:
            summary = self._manager.run(
                self._criteria,
                progress_cb=self.progress.emit,
                cancel_event=self._cancel_event,
            )
        except Exception:  # never let the worker die silently
            logger.exception("Search worker failed unexpectedly")
            now = utcnow()
            summary = SearchRunSummary(
                started_at=now,
                finished_at=now,
                status=SearchRunStatus.FAILED.value,
                errors=["search:unexpected"],
            )
        self.run_finished.emit(summary)


class DiscoverPage(BasePage):
    TITLE_KEY = "nav.discover"
    SUBTITLE_KEY = "page.discover.subtitle"

    def __init__(self, context: AppContext, parent: QWidget | None = None) -> None:
        super().__init__(context, parent)
        self._defaults = SearchDefaults()
        self._sources: list[DataSourceInfo] = []
        self._page = 0
        self._results_page: DiscoveredPage | None = None
        self._worker: SearchWorker | None = None
        self._running = False
        self._last_progress: SearchProgress | None = None
        self._last_summary: SearchRunSummary | None = None
        self._syncing = False

        layout = make_scroll_layout(self)

        self.banner = Banner()
        layout.addWidget(self.banner)
        self._build_run_card(layout)
        self._build_results_card(layout)
        self._build_search_card(layout)
        self._build_keywords_card(layout)
        self._build_sources_card(layout)
        layout.addStretch(1)

    # ------------------------------------------------------------- UI build
    def _build_run_card(self, layout: QVBoxLayout) -> None:
        card = Card()
        self.run_card = card
        self.run_title = QLabel()
        self.run_title.setObjectName("cardTitle")
        self.run_title.setWordWrap(True)
        self.run_subtitle = QLabel()
        self.run_subtitle.setObjectName("cardSubtitle")
        self.run_subtitle.setWordWrap(True)
        card.body.addWidget(self.run_title)
        card.body.addWidget(self.run_subtitle)

        file_row = QHBoxLayout()
        file_row.setSpacing(10)
        self.file_label = QLabel()
        self.file_label.setObjectName("fieldLabel")
        self.file_path_edit = QLineEdit()
        self.file_path_edit.setClearButtonEnabled(True)
        self.file_path_edit.editingFinished.connect(self._on_file_path_edited)
        self.browse_button = QPushButton()
        self.browse_button.setObjectName("secondaryButton")
        self.browse_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.browse_button.setIcon(make_icon("folder", COLORS["text"], 16))
        self.browse_button.clicked.connect(self._browse_file)
        file_row.addWidget(self.file_label)
        file_row.addWidget(self.file_path_edit, 1)
        file_row.addWidget(self.browse_button)
        card.body.addLayout(file_row)

        self.file_status_label = QLabel()
        self.file_status_label.setObjectName("muted")
        self.file_status_label.setWordWrap(True)
        self.file_hint_label = QLabel()
        self.file_hint_label.setObjectName("muted")
        self.file_hint_label.setWordWrap(True)
        card.body.addWidget(self.file_status_label)
        card.body.addWidget(self.file_hint_label)

        controls = QHBoxLayout()
        controls.setSpacing(10)
        self.start_button = QPushButton()
        self.start_button.setObjectName("primaryButton")
        self.start_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.start_button.clicked.connect(self.start_search)
        self.stop_button = QPushButton()
        self.stop_button.setObjectName("secondaryButton")
        self.stop_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.stop_button.setEnabled(False)
        self.stop_button.clicked.connect(self.stop_search)
        self.progress_bar = QProgressBar()
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setRange(0, 1)
        self.progress_bar.setValue(0)
        self.progress_bar.setMinimumWidth(180)
        self.progress_bar.setMaximumWidth(280)
        controls.addWidget(self.start_button)
        controls.addWidget(self.stop_button)
        controls.addWidget(self.progress_bar, 1)
        controls.addStretch(2)
        card.body.addLayout(controls)

        self.run_status_label = QLabel()
        self.run_status_label.setObjectName("muted")
        self.run_status_label.setWordWrap(True)
        self.run_status_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        card.body.addWidget(self.run_status_label)
        layout.addWidget(card)

    def _build_results_card(self, layout: QVBoxLayout) -> None:
        card = Card()
        self.results_card = card
        title_row = QHBoxLayout()
        title_row.setSpacing(10)
        self.results_title = QLabel()
        self.results_title.setObjectName("cardTitle")
        self.results_title.setWordWrap(True)
        self.results_summary = QLabel()
        self.results_summary.setObjectName("muted")
        self.class_filter_label = QLabel()
        self.class_filter_label.setObjectName("fieldLabel")
        self.class_filter = QComboBox()
        self.class_filter.setMinimumWidth(170)
        for value in _CLASSIFICATION_FILTERS:
            self.class_filter.addItem("", value or "")
        self.class_filter.currentIndexChanged.connect(self._on_class_filter_changed)
        title_row.addWidget(self.results_title)
        title_row.addStretch(1)
        title_row.addWidget(self.results_summary)
        title_row.addSpacing(8)
        title_row.addWidget(self.class_filter_label)
        title_row.addWidget(self.class_filter)
        card.body.addLayout(title_row)

        self.results_feedback = QLabel()
        self.results_feedback.setObjectName("muted")
        self.results_feedback.setWordWrap(True)
        self.results_feedback.setVisible(False)
        card.body.addWidget(self.results_feedback)

        self.results_note = QLabel()
        self.results_note.setObjectName("muted")
        self.results_note.setWordWrap(True)
        card.body.addWidget(self.results_note)

        self.results_table = DataTable()
        self.results_table.setMinimumHeight(300)
        self.results_table.setMaximumHeight(430)
        self.results_empty = EmptyState()
        self.results_empty.setMinimumHeight(260)
        card.body.addWidget(self.results_table)
        card.body.addWidget(self.results_empty)

        pagination = QHBoxLayout()
        pagination.setSpacing(8)
        self.page_label = QLabel()
        self.page_label.setObjectName("muted")
        self.prev_button = QPushButton()
        self.prev_button.setObjectName("secondaryButton")
        self.prev_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.prev_button.clicked.connect(self._on_prev_page)
        self.next_button = QPushButton()
        self.next_button.setObjectName("secondaryButton")
        self.next_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.next_button.clicked.connect(self._on_next_page)
        pagination.addWidget(self.page_label)
        pagination.addStretch(1)
        pagination.addWidget(self.prev_button)
        pagination.addWidget(self.next_button)
        self.pagination_widget = QWidget()
        self.pagination_widget.setLayout(pagination)
        card.body.addWidget(self.pagination_widget)
        layout.addWidget(card)

    def _build_search_card(self, layout: QVBoxLayout) -> None:
        card = Card()
        self.search_card = card
        self.search_title = QLabel()
        self.search_title.setObjectName("cardTitle")
        self.search_title.setWordWrap(True)
        self.search_subtitle = QLabel()
        self.search_subtitle.setObjectName("cardSubtitle")
        self.search_subtitle.setWordWrap(True)
        card.body.addWidget(self.search_title)
        card.body.addWidget(self.search_subtitle)

        grid = QGridLayout()
        grid.setHorizontalSpacing(18)
        grid.setVerticalSpacing(12)
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(3, 1)
        self.field_labels: dict[str, QLabel] = {}
        self.value_labels: dict[str, QLabel] = {}
        for key, row, column in _SEARCH_FIELDS:
            field_label = QLabel()
            field_label.setObjectName("fieldLabel")
            value_label = QLabel()
            value_label.setObjectName("valueText")
            value_label.setWordWrap(True)
            grid.addWidget(field_label, row, column)
            grid.addWidget(value_label, row, column + 1)
            self.field_labels[key] = field_label
            self.value_labels[key] = value_label
        card.body.addLayout(grid)
        layout.addWidget(card)

    def _build_keywords_card(self, layout: QVBoxLayout) -> None:
        card = Card()
        self.keywords_card = card
        title_row = QHBoxLayout()
        self.keywords_title = QLabel()
        self.keywords_title.setObjectName("cardTitle")
        self.keywords_badge = Badge("", "teal")
        title_row.addWidget(self.keywords_title)
        title_row.addStretch(1)
        title_row.addWidget(self.keywords_badge)
        self.keywords_empty = QLabel()
        self.keywords_empty.setObjectName("muted")
        self.keywords_empty.setWordWrap(True)
        self.keywords_chips = QWidget()
        self.keywords_chips_layout = QGridLayout(self.keywords_chips)
        self.keywords_chips_layout.setContentsMargins(0, 0, 0, 0)
        self.keywords_chips_layout.setHorizontalSpacing(8)
        self.keywords_chips_layout.setVerticalSpacing(8)
        for column in range(4):
            self.keywords_chips_layout.setColumnStretch(column, 1)
        card.body.addLayout(title_row)
        card.body.addWidget(self.keywords_chips)
        card.body.addWidget(self.keywords_empty)
        layout.addWidget(card)

    def _build_sources_card(self, layout: QVBoxLayout) -> None:
        card = Card()
        self.sources_card = card
        self.sources_title = QLabel()
        self.sources_title.setObjectName("cardTitle")
        self.sources_subtitle = QLabel()
        self.sources_subtitle.setObjectName("cardSubtitle")
        self.sources_subtitle.setWordWrap(True)
        self.sources_table = DataTable()
        self.sources_table.setMinimumHeight(120)
        self.sources_empty = QLabel()
        self.sources_empty.setObjectName("muted")
        self.sources_empty.setWordWrap(True)
        card.body.addWidget(self.sources_title)
        card.body.addWidget(self.sources_subtitle)
        card.body.addSpacing(2)
        card.body.addWidget(self.sources_table)
        card.body.addWidget(self.sources_empty)
        layout.addWidget(card)

    # ---------------------------------------------------------------- data
    def refresh(self) -> None:
        self._defaults = self.ctx.settings.get_search_defaults()
        self._sources = self.ctx.providers.list_data_sources()
        self._set_results_feedback("", error=False)
        if not self._running:
            self._last_summary = self.ctx.search.load_last_summary()
        self._render_static()
        self._render_results()

    def retranslate(self) -> None:
        self.refresh()

    # ------------------------------------------------------------- actions
    def start_search(self) -> None:
        if self._running:
            return
        if self._worker is not None and self._worker.isRunning():
            return
        self._persist_file_path()
        self._running = True
        self._last_progress = SearchProgress(phase="starting")
        self.progress_bar.setRange(0, 1)
        self.progress_bar.setValue(0)
        self._set_running_ui(True)
        self._render_run_status()

        criteria = self.ctx.search.build_criteria()
        worker = SearchWorker(self.ctx.search, criteria, self)
        worker.progress.connect(self._on_search_progress)
        worker.run_finished.connect(self._on_search_finished)
        worker.finished.connect(self._on_worker_thread_finished)
        self._worker = worker
        worker.start()

    def stop_search(self) -> None:
        if not self._running:
            return
        worker = self._worker
        if worker is not None and worker.isRunning():
            worker.cancel()
            self.stop_button.setEnabled(False)
            self._set_status(self.tr("discover.run.status.stopping"), "muted")

    def shutdown(self) -> None:
        """Cancel and wait for a running search (called when the window closes)."""
        worker = self._worker
        if worker is not None and worker.isRunning():
            worker.cancel()
            worker.wait(5000)

    # ------------------------------------------------------- background run
    def _on_search_progress(self, progress: SearchProgress) -> None:
        self._last_progress = progress
        if progress.keyword_total > 0:
            self.progress_bar.setRange(0, progress.keyword_total)
            self.progress_bar.setValue(
                max(0, min(progress.keywords_completed, progress.keyword_total))
            )
        if progress.phase == "searching" and progress.current_keyword:
            self._set_status(
                self.tr(
                    "discover.run.status.searching",
                    keyword=progress.current_keyword,
                    index=progress.keyword_index,
                    total=progress.keyword_total,
                    inserted=progress.inserted,
                    updated=progress.updated,
                ),
                "muted",
            )

    def _on_search_finished(self, summary: SearchRunSummary) -> None:
        self._running = False
        self._last_progress = None
        self._last_summary = summary
        self._page = 0
        self._set_running_ui(False)
        if summary.keywords_total > 0:
            self.progress_bar.setRange(0, summary.keywords_total)
            self.progress_bar.setValue(summary.keywords_searched)
        self._render_run_status()
        self._render_file_status()
        self._render_results()

    def _on_worker_thread_finished(self) -> None:
        worker = self.sender()
        if worker is self._worker:
            self._worker = None
        if isinstance(worker, SearchWorker):
            worker.deleteLater()

    def _set_running_ui(self, running: bool) -> None:
        self.start_button.setEnabled(not running)
        self.stop_button.setEnabled(running)
        self.file_path_edit.setEnabled(not running)
        self.browse_button.setEnabled(not running)
        self.class_filter.setEnabled(not running)
        page = self._results_page
        self.prev_button.setEnabled(not running and page is not None and page.has_previous)
        self.next_button.setEnabled(not running and page is not None and page.has_next)

    # ------------------------------------------------------------ file I/O
    def _persist_file_path(self) -> str:
        text = self.file_path_edit.text().strip()
        current = self.ctx.settings.get(SettingKey.DISCOVERY_FILE_PATH.value) or ""
        if text != current:
            self.ctx.settings.set(SettingKey.DISCOVERY_FILE_PATH.value, text)
        return text

    def _on_file_path_edited(self) -> None:
        if self._syncing or self._running:
            return
        self._persist_file_path()
        self._render_file_status()

    def _browse_file(self) -> None:
        if self._running:
            return
        current = self.file_path_edit.text().strip()
        start_dir = str(Path(current).expanduser().parent) if current else str(Path.home())
        selected, _filter = QFileDialog.getOpenFileName(
            self,
            self.tr("discover.run.file_label"),
            start_dir,
            "Data files (*.csv *.json *.jsonl);;All files (*)",
        )
        if not selected:
            return
        self.file_path_edit.setText(str(Path(selected)))
        self._persist_file_path()
        self._render_file_status()

    def set_file_path(self, path: str | Path) -> None:
        """Programmatically choose the local data file (used by tests/automation)."""
        self.file_path_edit.setText(str(path))
        self._persist_file_path()
        self._render_file_status()

    def _render_file_status(self) -> None:
        tr = self.tr
        raw = self.ctx.settings.get(SettingKey.DISCOVERY_FILE_PATH.value) or ""
        if self.file_path_edit.text().strip() != raw and not self._running:
            self.file_path_edit.setText(raw)
        text_value = raw.strip()
        if not text_value:
            self._set_label_style(self.file_status_label, "discover.run.file_none", "muted")
            return
        path = Path(text_value).expanduser()
        try:
            if not path.exists():
                self._set_label_style(self.file_status_label, "discover.run.file_missing", "feedbackError")
            elif not path.is_file():
                self._set_label_style(self.file_status_label, "discover.run.file_not_file", "feedbackError")
            else:
                size_kb = max(1, math.ceil(path.stat().st_size / 1024))
                self._set_label_style(
                    self.file_status_label, "discover.run.file_ok", "feedbackSuccess", size=size_kb
                )
        except OSError:
            self._set_label_style(self.file_status_label, "discover.run.file_missing", "feedbackError")

    # -------------------------------------------------------------- render
    def _set_status(self, text: str, object_name: str) -> None:
        self.run_status_label.setObjectName(object_name)
        repolish(self.run_status_label)
        self.run_status_label.setText(text)

    def _set_label_style(self, label: QLabel, key: str, object_name: str, **kwargs) -> None:
        label.setObjectName(object_name)
        repolish(label)
        label.setText(self.tr(key, **kwargs))

    def _render_run_status(self) -> None:
        tr = self.tr
        translator = self.ctx.translator
        if self._running:
            progress = self._last_progress
            if progress is not None and progress.phase == "searching" and progress.current_keyword:
                text = tr(
                    "discover.run.status.searching",
                    keyword=progress.current_keyword,
                    index=progress.keyword_index,
                    total=progress.keyword_total,
                    inserted=progress.inserted,
                    updated=progress.updated,
                )
            else:
                text = tr("discover.run.status.starting")
            self._set_status(text, "muted")
            self.run_status_label.setToolTip("")
            return

        summary = self._last_summary
        if summary is None:
            self._set_status(tr("discover.run.status.idle"), "muted")
            self.run_status_label.setToolTip("")
            return

        tooltip_lines: list[str] = []
        for provider_name, reason in summary.adapters_skipped.items():
            tooltip_lines.append(
                f"{source_display_name(translator, provider_name)}: {tr(f'source.skip.{reason}')}"
            )
        for error_token in summary.errors:
            tooltip_lines.append(provider_error_text(translator, error_token))
        self.run_status_label.setToolTip("\n".join(tooltip_lines))

        if summary.keywords_total == 0:
            self._set_status(tr("discover.run.status.no_keywords"), "muted")
        elif not summary.adapters_used:
            self._set_status(tr("discover.run.status.no_source"), "muted")
        elif summary.status == SearchRunStatus.FAILED.value:
            error_text = (
                provider_error_text(translator, summary.errors[0])
                if summary.errors
                else tr("provider_error.unexpected")
            )
            self._set_status(tr("discover.run.status.failed", error=error_text), "feedbackError")
        elif summary.status == SearchRunStatus.CANCELLED.value:
            self._set_status(
                tr(
                    "discover.run.status.cancelled",
                    inserted=summary.inserted,
                    updated=summary.updated,
                ),
                "muted",
            )
        elif summary.errors:
            self._set_status(
                tr(
                    "discover.run.status.completed_errors",
                    error=provider_error_text(translator, summary.errors[0]),
                ),
                "feedbackError",
            )
        else:
            self._set_status(
                tr(
                    "discover.run.status.completed",
                    keywords=summary.keywords_searched or summary.keywords_total,
                    received=summary.results_received,
                    inserted=summary.inserted,
                    updated=summary.updated,
                    duplicates=summary.duplicates_skipped,
                    invalid=summary.invalid_skipped,
                    filtered=summary.filtered_out,
                ),
                "feedbackSuccess" if (summary.inserted or summary.updated) else "muted",
            )

    def _render_static(self) -> None:
        tr = self.tr
        translator = self.ctx.translator

        self.banner.set_content(
            tr("discover.banner.title"),
            tr("discover.banner.text"),
            "info",
        )

        # Run card
        self.run_title.setText(tr("discover.run.title"))
        self.run_subtitle.setText(tr("discover.run.subtitle"))
        self.file_label.setText(tr("discover.run.file_label"))
        self.file_path_edit.setPlaceholderText(tr("discover.run.file_placeholder"))
        self.browse_button.setText(tr("discover.run.browse"))
        self.start_button.setText(tr("discover.run.start"))
        self.start_button.setIcon(make_icon("search", "#FFFFFF", 16))
        self.stop_button.setText(tr("discover.run.stop"))
        self.stop_button.setIcon(make_icon("ban", COLORS["text"], 16))
        self.file_hint_label.setText(tr("discover.run.hint_files"))
        if not self._running:
            file_path = self.ctx.settings.get(SettingKey.DISCOVERY_FILE_PATH.value) or ""
            if self.file_path_edit.text().strip() != file_path:
                self.file_path_edit.setText(file_path)
        self._render_file_status()
        self._render_run_status()

        # Results card chrome (table is rendered by _render_results)
        self.results_title.setText(tr("discover.results.title"))
        self.results_note.setText(tr("discover.results.note"))
        self.class_filter_label.setText(tr("discover.results.filter_label"))
        self.prev_button.setText(tr("discover.results.prev"))
        self.next_button.setText(tr("discover.results.next"))
        self._syncing = True
        try:
            for index, value in enumerate(_CLASSIFICATION_FILTERS):
                self.class_filter.setItemText(
                    index,
                    tr("discover.results.filter_all") if value is None else tr(f"classification.{value}"),
                )
        finally:
            self._syncing = False

        # Search settings card
        self.search_title.setText(tr("discover.search.title"))
        self.search_subtitle.setText(tr("discover.search.subtitle"))
        for key, label in self.field_labels.items():
            label.setText(tr(f"discover.search.{key}"))
        defaults = self._defaults
        self.value_labels["country"].setText(
            tr("option.country.all") if defaults.country == OPTION_ALL else defaults.country
        )
        self.value_labels["target_type"].setText(
            tr(f"option.account_type.{defaults.target_account_type}")
        )
        self.value_labels["field"].setText(
            tr("option.field.all") if defaults.field == OPTION_ALL else defaults.field
        )
        self.value_labels["languages"].setText(search_languages_label(translator, defaults.languages))
        self.value_labels["dedupe"].setText(
            tr("option.dedupe.on") if defaults.deduplicate else tr("option.dedupe.off")
        )
        self.value_labels["source_rule"].setText(tr("discover.search.source_rule_value"))

        # Enabled keywords card
        enabled_keywords = self.ctx.keywords.list_keywords(enabled_only=True)
        self.keywords_title.setText(tr("discover.keywords.title"))
        clear_layout(self.keywords_chips_layout)
        if enabled_keywords:
            self.keywords_badge.setText(tr("discover.keywords.count", count=len(enabled_keywords)))
            self.keywords_badge.setVisible(True)
            self.keywords_chips.setVisible(True)
            self.keywords_empty.setVisible(False)
            for index, kw in enumerate(enabled_keywords):
                index_row, index_col = divmod(index, 4)
                chip = Badge(kw.keyword, "teal")
                self.keywords_chips_layout.addWidget(
                    chip,
                    index_row,
                    index_col,
                    Qt.AlignmentFlag.AlignLeading | Qt.AlignmentFlag.AlignVCenter,
                )
        else:
            self.keywords_badge.setVisible(False)
            self.keywords_chips.setVisible(False)
            self.keywords_empty.setText(tr("discover.keywords.empty"))
            self.keywords_empty.setVisible(True)

        # Registered sources card
        self.sources_title.setText(tr("discover.sources.title"))
        self.sources_subtitle.setText(tr("discover.sources.subtitle"))
        self._render_sources_table()

    def _render_sources_table(self) -> None:
        tr = self.tr
        translator = self.ctx.translator
        self.sources_table.set_headers([tr(key) for key in _SOURCE_HEADER_KEYS])
        self.sources_table.setup_columns(stretch=5, contents=[0, 1, 2, 3, 4])

        has_sources = bool(self._sources)
        self.sources_table.setVisible(has_sources)
        self.sources_empty.setVisible(not has_sources)
        self.sources_empty.setText(tr("discover.sources.empty"))
        if not has_sources:
            self.sources_table.setRowCount(0)
            return

        self.sources_table.setRowCount(len(self._sources))
        for row_index, source in enumerate(self._sources):
            enabled_badge = badge_cell(
                tr("common.enabled") if source.enabled else tr("common.disabled"),
                "success" if source.enabled else "neutral",
            )
            auth_badge = badge_cell(
                tr(f"auth.{source.authorization_status}")
                if source.authorization_status
                else tr("auth.unverified"),
                auth_variant(source.authorization_status),
            )
            error_text = or_placeholder(source.last_error)
            self.sources_table.setItem(
                row_index,
                0,
                self.sources_table.make_item(
                    source_display_name(translator, source.source_name), tooltip=source.source_name
                ),
            )
            self.sources_table.setItem(
                row_index,
                1,
                self.sources_table.make_item(
                    source_type_label(translator, source.source_type), tooltip=source.source_type
                ),
            )
            self.sources_table.setCellWidget(row_index, 2, enabled_badge)
            self.sources_table.setCellWidget(row_index, 3, auth_badge)
            self.sources_table.setItem(
                row_index, 4, self.sources_table.make_item(format_datetime(source.last_checked_at))
            )
            self.sources_table.setItem(
                row_index, 5, self.sources_table.make_item(error_text, tooltip=source.last_error or "")
            )

    def _render_results(self) -> None:
        tr = self.tr
        translator = self.ctx.translator
        table = self.results_table
        table.set_headers([tr(key) for key in _RESULT_HEADER_KEYS])
        table.setup_columns(stretch=1, contents=[0, 2, 3, 4])
        # Fixed widths: badges and action buttons must never be clipped when
        # the language changes. All columns fit inside the page width.
        header = table.horizontalHeader()
        for column, width in ((5, 158), (6, 128), (7, 186)):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Interactive)
            table.setColumnWidth(column, width)

        classification = self.class_filter.currentData() or None
        page = self.ctx.accounts.list_discovered(
            classification=classification, limit=PAGE_SIZE, offset=self._page * PAGE_SIZE
        )
        if page.total > 0 and self._page >= page.page_count:
            self._page = page.page_count - 1
            page = self.ctx.accounts.list_discovered(
                classification=classification, limit=PAGE_SIZE, offset=self._page * PAGE_SIZE
            )
        self._results_page = page

        has_results = page.total > 0
        table.setVisible(has_results)
        self.results_empty.setVisible(not has_results)
        self.pagination_widget.setVisible(has_results)

        if not has_results:
            table.setRowCount(0)
            self.results_summary.setText("")
            if classification is not None:
                self.results_empty.set_content(
                    tr("discover.results.empty_filter.title"),
                    tr("discover.results.empty_filter.text"),
                    "search",
                )
            else:
                self.results_empty.set_content(
                    tr("discover.results.empty.title"),
                    tr("discover.results.empty.text"),
                    "search",
                )
        else:
            self.results_summary.setText(
                tr(
                    "discover.results.showing",
                    start=page.showing_from,
                    end=page.showing_to,
                    total=page.total,
                )
            )
            table.setRowCount(len(page.items))
            for row_index, item in enumerate(page.items):
                username_tooltip = "\n".join(
                    part
                    for part in (
                        item.profile_url or "",
                        f"{tr('discover.results.col.last_seen')}: {format_datetime(item.last_seen_at)}",
                    )
                    if part
                )
                table.setItem(
                    row_index,
                    0,
                    table.make_item(ltr_text(f"@{item.username}"), tooltip=username_tooltip),
                )
                table.setItem(row_index, 1, table.make_item(or_placeholder(item.display_name)))
                table.setItem(
                    row_index, 2, table.make_item(account_type_label(translator, item.account_type))
                )
                table.setItem(row_index, 3, table.make_item(format_count(item.followers_count)))
                table.setItem(row_index, 4, table.make_item(format_score(item.relevance_score)))
                if item.classification:
                    table.setCellWidget(
                        row_index,
                        5,
                        badge_cell(
                            tr(f"classification.{item.classification}"),
                            classification_variant(item.classification),
                        ),
                    )
                else:
                    table.setItem(row_index, 5, table.make_item(tr("common.none")))

                source_text = source_display_name(translator, item.source_name)
                tooltip_lines = [source_text]
                if item.source_name:
                    tooltip_lines.append(item.source_name)
                if item.discovery_keyword:
                    tooltip_lines.append(
                        tr("discover.results.tooltip_keyword", keyword=item.discovery_keyword)
                    )
                table.setItem(
                    row_index, 6, table.make_item(source_text, tooltip="\n".join(tooltip_lines))
                )
                table.setCellWidget(row_index, 7, self._build_result_actions(item, tr))
                table.setRowHeight(row_index, 46)

        self.page_label.setText(
            tr(
                "discover.results.page",
                current=page.page_index + 1,
                total=page.page_count,
            )
        )
        self.prev_button.setEnabled(not self._running and page.has_previous)
        self.next_button.setEnabled(not self._running and page.has_next)

    # --------------------------------------------------- add to queue actions
    def _build_result_actions(self, item: DiscoveredAccountRow, tr) -> QWidget:
        container = QWidget()
        layout = QHBoxLayout(container)
        layout.setContentsMargins(6, 4, 6, 4)
        layout.setSpacing(4)

        follow_button = QPushButton(tr("action.add_follow"))
        follow_button.setObjectName("tableFollowAction")
        follow_button.setToolTip(tr("action.add_follow.tooltip"))
        follow_button.setCursor(Qt.CursorShape.PointingHandCursor)
        follow_button.clicked.connect(
            lambda _checked=False, account=item: self._add_discover_follow(account)
        )
        unfollow_button = QPushButton(tr("action.add_unfollow"))
        unfollow_button.setObjectName("tableUnfollowAction")
        unfollow_button.setToolTip(tr("action.add_unfollow.tooltip"))
        unfollow_button.setCursor(Qt.CursorShape.PointingHandCursor)
        unfollow_button.clicked.connect(
            lambda _checked=False, account=item: self._add_discover_unfollow(account)
        )
        layout.addWidget(follow_button)
        layout.addWidget(unfollow_button)
        layout.addStretch(1)
        return container

    def _set_results_feedback(self, text: str, *, error: bool) -> None:
        if not text:
            self.results_feedback.setText("")
            self.results_feedback.setVisible(False)
            return
        self.results_feedback.setObjectName("feedbackError" if error else "feedbackSuccess")
        repolish(self.results_feedback)
        self.results_feedback.setText(text)
        self.results_feedback.setVisible(True)

    def _add_discover_follow(self, account: DiscoveredAccountRow) -> None:
        try:
            operation = self.ctx.operation_manager.add_follow(
                account.id, reason="reason.added_from_discovery"
            )
        except OperationError as exc:
            self._set_results_feedback(
                operation_error_text(self.ctx.translator, exc.code), error=True
            )
            return
        self._set_results_feedback(
            self.tr(
                "discover.action.added",
                username=ltr_text(f"@{account.username}"),
                queue=self.tr("queue.name.follow"),
                status=self.tr(f"status.{operation.status}"),
            ),
            error=False,
        )

    def _add_discover_unfollow(self, account: DiscoveredAccountRow) -> None:
        reason = ask_unfollow_reason(self, self.ctx.translator)
        if not reason:
            return
        try:
            operation = self.ctx.operation_manager.add_unfollow(account.id, reason)
        except OperationError as exc:
            self._set_results_feedback(
                operation_error_text(self.ctx.translator, exc.code), error=True
            )
            return
        self._set_results_feedback(
            self.tr(
                "discover.action.added",
                username=ltr_text(f"@{account.username}"),
                queue=self.tr("queue.name.unfollow"),
                status=self.tr(f"status.{operation.status}"),
            ),
            error=False,
        )

    # ----------------------------------------------------------- pagination
    def _on_class_filter_changed(self, _index: int) -> None:
        if self._syncing or self._running:
            return
        self._page = 0
        self._render_results()

    def _on_prev_page(self) -> None:
        if self._running or self._page <= 0:
            return
        self._page -= 1
        self._render_results()

    def _on_next_page(self) -> None:
        if self._running or self._results_page is None or not self._results_page.has_next:
            return
        self._page += 1
        self._render_results()
