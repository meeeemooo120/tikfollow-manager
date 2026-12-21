"""Dashboard page: live statistics computed from the SQLite database."""

from __future__ import annotations

from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from app.context import AppContext
from app.services.dashboard_service import DashboardStats
from app.services.provider_service import CapabilityInfo
from app.ui.base_page import BasePage, make_scroll_layout
from app.ui.formatting import format_datetime
from app.ui.theme import COLORS
from app.ui.widgets import Badge, Banner, Card, IconChip, StatCard, clear_layout

_STAT_SPECS: tuple[tuple[str, str, str], ...] = (
    ("total_accounts", "users", COLORS["teal"]),
    ("follow_back_accounts", "repeat", COLORS["sky"]),
    ("high_relevance_accounts", "star", COLORS["amber"]),
    ("follow_queue_count", "user-plus", COLORS["purple"]),
    ("unfollow_queue_count", "user-minus", COLORS["rose"]),
    ("succeeded_operations", "check-circle", COLORS["success"]),
    ("failed_operations", "x-circle", COLORS["danger"]),
    ("unsupported_operations", "ban", COLORS["slate"]),
)

_CAPABILITY_ICONS: dict[str, str] = {
    "discover_accounts": "search",
    "read_account": "users",
    "follow": "user-plus",
    "unfollow": "user-minus",
}


class DashboardPage(BasePage):
    TITLE_KEY = "nav.dashboard"
    SUBTITLE_KEY = "page.dashboard.subtitle"

    def __init__(self, context: AppContext, parent: QWidget | None = None) -> None:
        super().__init__(context, parent)
        self._stats = DashboardStats()
        self._capabilities: list[CapabilityInfo] = []

        layout = make_scroll_layout(self)

        self.banner = Banner()
        layout.addWidget(self.banner)

        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(14)
        self.stat_cards: dict[str, StatCard] = {}
        for index, (key, icon_name, accent) in enumerate(_STAT_SPECS):
            card = StatCard(icon_name, accent)
            grid.addWidget(card, index // 4, index % 4)
            self.stat_cards[key] = card
        for column in range(4):
            grid.setColumnStretch(column, 1)
        layout.addLayout(grid)

        bottom = QHBoxLayout()
        bottom.setSpacing(16)

        # Last discovery card
        self.last_card = Card()
        self.last_title = QLabel()
        self.last_title.setObjectName("cardTitle")
        self.last_title.setWordWrap(True)
        self.last_value = QLabel()
        self.last_value.setWordWrap(True)
        self.last_value.setStyleSheet("font-size: 20px; font-weight: 700; color: #0F172A;")
        self.last_caption = QLabel()
        self.last_caption.setObjectName("muted")
        self.last_caption.setWordWrap(True)
        self.keywords_summary = QLabel()
        self.keywords_summary.setObjectName("muted")
        self.keywords_summary.setWordWrap(True)
        self.last_card.body.addWidget(self.last_title)
        self.last_card.body.addWidget(self.last_value)
        self.last_card.body.addWidget(self.last_caption)
        self.last_card.body.addSpacing(6)
        self.last_card.body.addWidget(self.keywords_summary)
        self.last_card.body.addStretch(1)
        bottom.addWidget(self.last_card, 1)

        # Official connector readiness card
        self.provider_card = Card()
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
        self.provider_card.body.addWidget(self.provider_title)
        self.provider_card.body.addWidget(self.provider_subtitle)
        self.provider_card.body.addSpacing(4)
        self.provider_card.body.addWidget(self.provider_rows)
        self.provider_card.body.addWidget(self.provider_empty)
        self.provider_card.body.addStretch(1)
        bottom.addWidget(self.provider_card, 1)

        layout.addLayout(bottom)
        layout.addStretch(1)

    # -- data ---------------------------------------------------------------
    def refresh(self) -> None:
        self._stats = self.ctx.dashboard.get_stats()
        self._capabilities = self.ctx.providers.list_capabilities()
        self._render()

    def retranslate(self) -> None:
        self.refresh()

    # -- rendering ----------------------------------------------------------
    def _render(self) -> None:
        tr = self.tr
        stats = self._stats

        if self.ctx.providers.any_execution_supported():
            self.banner.set_content(
                tr("dashboard.banner.title.supported"),
                tr("dashboard.banner.text.supported"),
                "info",
            )
        else:
            self.banner.set_content(
                tr("dashboard.banner.title.unsupported"),
                tr("dashboard.banner.text.unsupported"),
                "warning",
            )

        values: dict[str, int] = {
            "total_accounts": stats.total_accounts,
            "follow_back_accounts": stats.follow_back_accounts,
            "high_relevance_accounts": stats.high_relevance_accounts,
            "follow_queue_count": stats.follow_queue_count,
            "unfollow_queue_count": stats.unfollow_queue_count,
            "succeeded_operations": stats.succeeded_operations,
            "failed_operations": stats.failed_operations,
            "unsupported_operations": stats.unsupported_operations,
        }
        for key, card in self.stat_cards.items():
            card.set_labels(tr(f"stat.{key}.title"), tr(f"stat.{key}.hint"))
            card.set_value(values[key])

        self.last_title.setText(tr("dashboard.last_discovery.title"))
        if stats.last_discovery_at is None:
            self.last_value.setText(tr("dashboard.last_discovery.none"))
        else:
            self.last_value.setText(format_datetime(stats.last_discovery_at))
        self.last_caption.setText(tr("dashboard.last_discovery.label"))
        self.keywords_summary.setText(
            tr("dashboard.keywords.summary", active=stats.active_keywords, total=stats.total_keywords)
        )

        self.provider_title.setText(tr("dashboard.provider.title"))
        self.provider_subtitle.setText(tr("dashboard.provider.subtitle"))
        clear_layout(self.provider_rows_layout)

        has_capabilities = bool(self._capabilities)
        self.provider_rows.setVisible(has_capabilities)
        self.provider_empty.setVisible(not has_capabilities)
        if not has_capabilities:
            self.provider_empty.setText(tr("dashboard.provider.empty"))
            return

        for capability in self._capabilities:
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
            badge = Badge()
            if capability.is_supported:
                badge.set(tr("common.supported"), "success")
            else:
                badge.set(tr("common.unsupported"), "purple")
            row_layout.addWidget(chip)
            row_layout.addWidget(label, 1)
            row_layout.addWidget(badge)
            self.provider_rows_layout.addWidget(row)
