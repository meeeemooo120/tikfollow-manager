"""User-interface tests (headless via the Qt offscreen platform)."""

from __future__ import annotations

from datetime import timedelta

from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QPushButton

from app.context import create_context
from app.database.models import DiscoveredAccount, OperationQueue, utcnow
from app.main import create_main_window
from app.ui.formatting import ltr_text
from app.ui.widgets import Badge

NAV_KEYS = (
    "nav.dashboard",
    "nav.discover",
    "nav.auto_follow",
    "nav.auto_unfollow",
    "nav.history",
    "nav.settings",
)


def _seed_operations(context) -> None:
    """Insert four accounts and four operations with distinct timestamps."""
    now = utcnow()
    with context.database.session() as session:
        alice = DiscoveredAccount(
            username="alice.fb",
            profile_url="https://www.tiktok.com/@alice.fb",
            discovery_keyword="Follow Back",
            relevance_score=88.0,
            classification="high",
            last_seen_at=now - timedelta(hours=2),
        )
        bob = DiscoveredAccount(
            username="bob",
            discovery_keyword="F4F",
            relevance_score=65.0,
            classification="medium",
            last_seen_at=now - timedelta(hours=1),
        )
        carol = DiscoveredAccount(
            username="carol",
            discovery_keyword="فولو باك",
            last_seen_at=now - timedelta(hours=3),
        )
        dave = DiscoveredAccount(username="dave", last_seen_at=now - timedelta(hours=4))
        session.add_all([alice, bob, carol, dave])
        session.flush()
        session.add_all(
            [
                OperationQueue(
                    account_id=bob.id,
                    operation_type="follow",
                    status="succeeded",
                    reason="مرشح",
                    result_message="تم بتأكيد رسمي",
                    source_provider="official_tiktok",
                    created_at=now - timedelta(minutes=40),
                    started_at=now - timedelta(minutes=39),
                    completed_at=now - timedelta(minutes=38),
                ),
                OperationQueue(
                    account_id=alice.id,
                    operation_type="follow",
                    status="awaiting_authorized_provider",
                    reason="مرشح تلقائي",
                    created_at=now - timedelta(minutes=20),
                ),
                OperationQueue(
                    account_id=carol.id,
                    operation_type="unfollow",
                    status="queued",
                    reason="الحساب غير نشط وفق البيانات العامة",
                    created_at=now - timedelta(minutes=10),
                ),
                OperationQueue(
                    account_id=dave.id,
                    operation_type="follow",
                    status="unsupported",
                    reason="لا توجد صلاحية رسمية",
                    error_message="Unsupported: missing authorized capability",
                    created_at=now - timedelta(minutes=5),
                ),
            ]
        )


def _cell_badge_text(table, row: int, column: int) -> str:
    container = table.cellWidget(row, column)
    assert container is not None, f"no badge cell widget at ({row}, {column})"
    badge = container.findChild(Badge)
    assert badge is not None
    return badge.text()


# ---------------------------------------------------------------- shell/nav
def test_main_window_structure(window, context):
    assert window.windowTitle() == "TikFollow Manager"
    assert window.stack.count() == 6
    assert [type(page).__name__ for page in window.pages] == [
        "DashboardPage",
        "DiscoverPage",
        "AutoFollowPage",
        "AutoUnfollowPage",
        "OperationHistoryPage",
        "SettingsPage",
    ]
    assert [button.label_text for button in window.nav_buttons] == [
        context.translator.tr(key) for key in NAV_KEYS
    ]
    assert window.current_index == 0
    assert window.nav_buttons[0].isChecked()
    assert window.page_title.text() == context.translator.tr("nav.dashboard")
    assert window.page_subtitle.text() == context.translator.tr("page.dashboard.subtitle")


def test_navigation_clicks_switch_pages_and_header(window, qapp):
    for index in (1, 5, 2, 4, 3, 0):
        window.nav_buttons[index].click()
        qapp.processEvents()
        assert window.stack.currentIndex() == index
        assert window.current_page is window.pages[index]
        assert window.nav_buttons[index].isChecked()
        assert sum(button.isChecked() for button in window.nav_buttons) == 1
        assert window.page_title.text() == window.translator.tr(NAV_KEYS[index])
        assert window.page_subtitle.text() == window.translator.tr(window.pages[index].SUBTITLE_KEY)


def test_page_subtitles_are_registered_for_every_page(window):
    for page in window.pages:
        assert window.translator.tr(page.TITLE_KEY) not in ("", page.TITLE_KEY)
        assert window.translator.tr(page.SUBTITLE_KEY) not in ("", page.SUBTITLE_KEY)


# ---------------------------------------------------------------- RTL / LTR
def _sidebar_x(window) -> int:
    return window.sidebar.mapTo(window, QPoint(0, 0)).x()


def _content_x(window) -> int:
    return window.content.mapTo(window, QPoint(0, 0)).x()


def test_arabic_is_rtl_and_english_is_ltr_with_live_toggle(window, context, qapp):
    assert context.translator.language == "ar"
    assert window.layoutDirection() == Qt.LayoutDirection.RightToLeft
    assert qapp.layoutDirection() == Qt.LayoutDirection.RightToLeft
    window.resize(1360, 860)
    qapp.processEvents()
    assert _sidebar_x(window) > _content_x(window)  # sidebar on the right in RTL
    assert window.lang_button.text() == "English"

    # Toggle to English from the header button.
    window.lang_button.click()
    qapp.processEvents()
    assert context.translator.language == "en"
    assert context.settings.get_language() == "en"
    assert window.layoutDirection() == Qt.LayoutDirection.LeftToRight
    assert qapp.layoutDirection() == Qt.LayoutDirection.LeftToRight
    assert [button.label_text for button in window.nav_buttons] == [
        "Dashboard",
        "Discover Accounts",
        "Auto Follow",
        "Auto Unfollow",
        "Operation History",
        "Settings",
    ]
    assert window.page_title.text() == "Dashboard"
    assert window.lang_button.text() == "العربية"
    qapp.processEvents()
    assert _sidebar_x(window) < _content_x(window)  # sidebar on the left in LTR

    # And back to Arabic.
    window.lang_button.click()
    qapp.processEvents()
    assert context.translator.language == "ar"
    assert context.settings.get_language() == "ar"
    assert window.layoutDirection() == Qt.LayoutDirection.RightToLeft
    assert window.page_title.text() == "لوحة التحكم"
    assert window.nav_buttons[5].label_text == "الإعدادات"
    qapp.processEvents()
    assert _sidebar_x(window) > _content_x(window)


def test_settings_language_combo_switches_language(window, context, qapp):
    window.navigate(5)
    qapp.processEvents()
    settings = window.pages[5]
    assert settings.lang_combo.currentData() == "ar"

    settings.lang_combo.setCurrentIndex(settings.lang_combo.findData("en"))
    qapp.processEvents()
    assert context.translator.language == "en"
    assert context.settings.get_language() == "en"
    assert window.layoutDirection() == Qt.LayoutDirection.LeftToRight
    assert window.page_title.text() == "Settings"
    assert settings.lang_title.text() == "Application language"
    assert settings.keywords_title.text() == "Search keywords"
    assert settings.lang_combo.currentData() == "en"

    settings.lang_combo.setCurrentIndex(settings.lang_combo.findData("ar"))
    qapp.processEvents()
    assert context.translator.language == "ar"
    assert window.layoutDirection() == Qt.LayoutDirection.RightToLeft
    assert window.page_title.text() == "الإعدادات"


def test_language_choice_persists_across_restart(tmp_path, qapp):
    ctx1 = create_context(tmp_path / "restart")
    win1 = create_main_window(ctx1)
    win1.show()
    qapp.processEvents()
    win1.lang_button.click()
    qapp.processEvents()
    assert ctx1.settings.get_language() == "en"
    win1.close()
    win1.deleteLater()
    ctx1.close()
    qapp.processEvents()

    ctx2 = create_context(tmp_path / "restart")
    win2 = create_main_window(ctx2)
    try:
        assert ctx2.translator.language == "en"
        assert win2.layoutDirection() == Qt.LayoutDirection.LeftToRight
        assert win2.nav_buttons[0].label_text == "Dashboard"
        assert win2.page_title.text() == "Dashboard"
    finally:
        win2.close()
        win2.deleteLater()
        ctx2.close()
        qapp.processEvents()


# ---------------------------------------------------------------- dashboard
def test_dashboard_shows_live_stats_from_database(window, context, qapp):
    _seed_operations(context)
    window.navigate(0)
    qapp.processEvents()
    dashboard = window.pages[0]

    values = {key: card.value_label.text() for key, card in dashboard.stat_cards.items()}
    assert values == {
        "total_accounts": "4",
        "follow_back_accounts": "3",
        "high_relevance_accounts": "1",
        "follow_queue_count": "3",
        "unfollow_queue_count": "1",
        "succeeded_operations": "1",
        "failed_operations": "0",
        "unsupported_operations": "1",
    }
    tr = context.translator.tr
    assert dashboard.banner.variant == "warning"
    assert dashboard.banner.title_label.text() == tr("dashboard.banner.title.unsupported")
    assert dashboard.last_value.text() != tr("dashboard.last_discovery.none")
    assert dashboard.last_caption.text() == tr("dashboard.last_discovery.label")
    assert dashboard.keywords_summary.text() == tr("dashboard.keywords.summary", active=15, total=15)
    assert dashboard.provider_rows_layout.count() == 4
    badges = dashboard.provider_rows.findChildren(Badge)
    assert [badge.text() for badge in badges] == [tr("common.unsupported")] * 4

    # Titles must be real translations, never raw keys.
    for card in dashboard.stat_cards.values():
        assert not card.title_label.text().startswith("stat.")
        assert not card.hint_label.text().startswith("stat.")


def test_dashboard_retranslates_after_language_switch(window, context, qapp):
    _seed_operations(context)
    window.navigate(0)
    qapp.processEvents()
    dashboard = window.pages[0]
    window.lang_button.click()
    qapp.processEvents()

    assert dashboard.banner.title_label.text() == context.translator.tr("dashboard.banner.title.unsupported")
    assert dashboard.stat_cards["total_accounts"].title_label.text() == "Total discovered accounts"
    assert dashboard.stat_cards["total_accounts"].value_label.text() == "4"
    assert dashboard.provider_title.text() == "Official connector readiness"
    badges = dashboard.provider_rows.findChildren(Badge)
    assert [badge.text() for badge in badges] == ["Unsupported"] * 4


# ------------------------------------------------------------------ discover
def test_discover_page_reflects_database_and_language(window, context, qapp):
    window.navigate(1)
    qapp.processEvents()
    page = window.pages[1]
    tr = context.translator.tr

    assert page.sources_table.rowCount() == 2
    assert page.sources_table.item(0, 0).text() == tr("source.official_tiktok")
    assert page.sources_table.item(0, 0).toolTip() == "official_tiktok"
    assert page.sources_table.item(0, 1).text() == tr("source_type.official_api")
    assert page.sources_table.item(1, 0).text() == tr("source.authorized_file_import")
    assert page.sources_table.item(1, 1).text() == tr("source_type.local_file")
    assert page.keywords_chips_layout.count() == 15
    assert page.keywords_badge.text() == tr("discover.keywords.count", count=15)
    assert page.value_labels["country"].text() == "جميع الدول"
    assert page.value_labels["target_type"].text() == "شخصي (Personal)"
    assert page.value_labels["dedupe"].text() == "مفعّلة"
    assert page.value_labels["languages"].text() == "العربية والإنجليزية"
    assert page.sources_table.isVisible()
    assert page.banner.variant == "info"

    # Database changes are reflected on the next refresh: +1 added, -1 disabled.
    context.keywords.add_keyword("كلمة جديدة")
    first = context.keywords.list_keywords()[0]
    context.keywords.set_enabled(first.id, False)
    page.refresh()
    qapp.processEvents()
    assert page.keywords_chips_layout.count() == 15
    assert page.keywords_badge.text() == "15 كلمة مفعّلة"

    # Language switch re-renders the whole page.
    window.lang_button.click()
    qapp.processEvents()
    assert page.value_labels["country"].text() == "All countries"
    assert page.value_labels["dedupe"].text() == "Enabled"
    assert page.field_labels["target_type"].text() == "Target account type"
    assert page.keywords_badge.text() == "15 enabled keyword(s)"
    assert page.sources_table.horizontalHeaderItem(0).text() == "Source"
    assert page.sources_table.item(0, 0).text() == "Official TikTok connector"
    assert page.sources_table.item(1, 0).text() == "Local data file"
    assert page.results_empty.title_label.text() == "No discovered accounts yet"
    assert page.run_title.text() == "Run search"
    assert page.keywords_chips_layout.count() == 15


def test_discover_page_handles_no_enabled_keywords(window, context, qapp):
    for keyword in context.keywords.list_keywords():
        context.keywords.set_enabled(keyword.id, False)
    window.navigate(1)
    qapp.processEvents()
    page = window.pages[1]
    assert page.keywords_chips_layout.count() == 0
    assert page.keywords_empty.isVisible()
    assert page.keywords_empty.text() == context.translator.tr("discover.keywords.empty")
    assert not page.keywords_badge.isVisible()


# --------------------------------------------------------------- queue pages
def test_queue_pages_show_empty_states_and_unsupported_policy(window, context, qapp):
    tr = context.translator.tr

    window.navigate(2)
    qapp.processEvents()
    follow = window.pages[2]
    assert follow.panel.empty_state.isVisible()
    assert not follow.panel.table.isVisible()
    assert follow.panel.empty_state.title_label.text() == tr("queue.empty.follow.title")
    assert follow.banner.variant == "warning"
    assert follow.banner.title_label.text() == tr("follow.banner.title.unsupported")
    assert follow.note_label.text() == tr("queue.note.follow")

    window.navigate(3)
    qapp.processEvents()
    unfollow = window.pages[3]
    assert unfollow.panel.empty_state.isVisible()
    assert not unfollow.panel.table.isVisible()
    assert unfollow.panel.empty_state.title_label.text() == tr("queue.empty.unfollow.title")
    assert unfollow.banner.variant == "warning"
    assert unfollow.banner.title_label.text() == tr("unfollow.banner.title.unsupported")
    assert unfollow.note_label.text() == tr("queue.note.unfollow")

    window.navigate(4)
    qapp.processEvents()
    history = window.pages[4]
    assert history.panel.empty_state.isVisible()
    assert not history.panel.table.isVisible()
    assert history.panel.empty_state.title_label.text() == tr("history.empty.title")
    assert history.note_label.text() == tr("history.note")


def test_queue_and_history_pages_display_stored_operations(window, context, qapp):
    _seed_operations(context)
    tr = context.translator.tr

    window.navigate(2)
    qapp.processEvents()
    follow = window.pages[2]
    table = follow.table
    assert table.isVisible()
    assert not follow.panel.empty_state.isVisible()
    assert table.rowCount() == 3  # three Follow operations (unfollow row excluded)
    assert table.columnCount() == 8  # select, username, url, score, added, status, reason, actions
    assert [table.item(row, 1).text() for row in range(3)] == [
        ltr_text("@dave"),
        ltr_text("@alice.fb"),
        ltr_text("@bob"),
    ]
    assert [_cell_badge_text(table, row, 5) for row in range(3)] == [
        tr("status_short.unsupported"),
        tr("status_short.awaiting_authorized_provider"),
        tr("status_short.succeeded"),
    ]
    assert table.item(2, 3).text() == "65"  # 65.0 formatted without trailing .0
    assert table.item(1, 2).text() == ltr_text("https://www.tiktok.com/@alice.fb")
    assert table.item(0, 2).text() == "—"
    assert table.item(0, 6).text() == "Unsupported: missing authorized capability"
    assert table.item(1, 6).text() == tr("reason.awaiting_authorized_provider")
    assert table.item(2, 6).text() == "تم بتأكيد رسمي"
    # Per-row action buttons exist in the actions column.
    assert table.cellWidget(0, 7) is not None
    assert [_button.objectName() for _button in table.cellWidget(0, 7).findChildren(QPushButton)] == [
        "tableActionButton",  # open
        "tableActionButton",  # refresh status
        "tableActionButton",  # remove from list
    ]
    assert [_button.objectName() for _button in table.cellWidget(1, 7).findChildren(QPushButton)] == [
        "tableActionButton",  # open
        "tableDangerAction",  # cancel active request
        "tableActionButton",  # refresh status
    ]

    window.navigate(3)
    qapp.processEvents()
    unfollow = window.pages[3]
    assert unfollow.table.rowCount() == 1
    assert unfollow.table.columnCount() == 7  # select, username, url, reason, added, status, actions
    assert unfollow.table.item(0, 1).text() == ltr_text("@carol")
    assert unfollow.table.item(0, 3).text() == "الحساب غير نشط وفق البيانات العامة"
    assert _cell_badge_text(unfollow.table, 0, 5) == tr("status_short.queued")
    assert unfollow.table.cellWidget(0, 6) is not None
    assert not unfollow.panel.empty_state.isVisible()

    window.navigate(4)
    qapp.processEvents()
    history = window.pages[4]
    history_table = history.table
    assert history_table.isVisible()
    assert history_table.columnCount() == 8
    assert history_table.rowCount() == 4
    assert [history_table.horizontalHeaderItem(col).text() for col in range(8)] == [
        tr(f"history.col.{key}")
        for key in ("type", "username", "created_at", "executed_at", "provider", "status", "result", "error")
    ]
    # Newest first: dave (unsupported follow), carol (queued unfollow), alice, bob (succeeded).
    assert [history_table.item(row, 1).text() for row in range(4)] == [
        ltr_text("@dave"),
        ltr_text("@carol"),
        ltr_text("@alice.fb"),
        ltr_text("@bob"),
    ]
    assert _cell_badge_text(history_table, 0, 0) == "متابعة"
    assert _cell_badge_text(history_table, 1, 0) == "إلغاء متابعة"
    assert _cell_badge_text(history_table, 0, 5) == "غير مدعومة"
    assert history_table.item(0, 7).text() == "Unsupported: missing authorized capability"
    assert history_table.item(3, 4).text() == ltr_text("official_tiktok")
    assert history_table.item(3, 6).text() == "تم بتأكيد رسمي"
    assert history_table.item(3, 3).text() != "—"  # completed_at is displayed
    assert history_table.item(2, 3).text() == "—"  # alice never started
    # Seeded rows were inserted directly without logs → the log panel explains that.
    assert not history.logs_table.isVisible()
    assert history.logs_hint.text() == tr("history.logs.empty")
    assert history.logs_title.text() == tr("history.logs.title")

    # English re-translation of live table headers and badges.
    window.lang_button.click()
    qapp.processEvents()
    assert history_table.horizontalHeaderItem(0).text() == "Operation type"
    assert history_table.horizontalHeaderItem(5).text() == "Status"
    assert _cell_badge_text(history_table, 0, 5) == "Unsupported"
    assert _cell_badge_text(history_table, 1, 0) == "Unfollow"
    window.navigate(2)
    qapp.processEvents()
    assert follow.table.horizontalHeaderItem(1).text() == "Username"
    assert follow.banner.title_label.text() == "Automated following is not available"


# ------------------------------------------------------------------ settings
def test_settings_keyword_crud_via_ui(window, context, qapp):
    window.navigate(5)
    qapp.processEvents()
    settings = window.pages[5]
    tr = context.translator.tr
    assert settings.keywords_table.rowCount() == 15

    # Add via button.
    settings.keyword_input.setText("متابعة فورية")
    settings.add_keyword_button.click()
    qapp.processEvents()
    assert settings.keywords_table.rowCount() == 16
    added = [kw for kw in context.keywords.list_keywords() if kw.keyword == "متابعة فورية"]
    assert len(added) == 1
    assert added[0].language == "ar"
    assert added[0].enabled is True
    assert settings.keyword_feedback.text() == tr("settings.keywords.status.added")
    assert settings.keyword_feedback.objectName() == "feedbackSuccess"
    assert settings.keyword_input.text() == ""
    assert settings.keyword_input.property("invalid") == "false"

    # Duplicate is rejected with a visible error and the input is kept.
    settings.keyword_input.setText("متابعة فورية")
    settings.add_keyword_button.click()
    qapp.processEvents()
    assert settings.keywords_table.rowCount() == 16
    assert settings.keyword_feedback.text() == tr("settings.keywords.error.duplicate")
    assert settings.keyword_feedback.objectName() == "feedbackError"
    assert settings.keyword_input.property("invalid") == "true"
    assert settings.keyword_input.text() == "متابعة فورية"

    # Editing the text clears the error styling.
    settings.keyword_input.setText("متابعة فورية 2")
    qapp.processEvents()
    assert settings.keyword_input.property("invalid") == "false"
    assert not settings.keyword_feedback.isVisible()

    # Blank keyword is rejected.
    settings.keyword_input.setText("   ")
    settings.add_keyword_button.click()
    qapp.processEvents()
    assert settings.keyword_feedback.text() == tr("settings.keywords.error.empty")
    assert settings.keywords_table.rowCount() == 16

    # Explicit language override (Arabic) for an English-text keyword.
    settings.keyword_input.setText("Daily Follow")
    settings.keyword_lang_combo.setCurrentIndex(settings.keyword_lang_combo.findData("ar"))
    settings.add_keyword_button.click()
    qapp.processEvents()
    daily = [kw for kw in context.keywords.list_keywords() if kw.keyword == "Daily Follow"]
    assert len(daily) == 1 and daily[0].language == "ar"
    assert settings.keywords_table.rowCount() == 17

    # Toggle enabled through the table checkbox.
    checkbox = settings._keyword_checkboxes[daily[0].id]
    assert checkbox.isChecked()
    checkbox.setChecked(False)
    qapp.processEvents()
    assert context.keywords.get(daily[0].id).enabled is False
    item = settings.keywords_table.item(settings._keyword_rows[daily[0].id], 0)
    assert item.foreground().color().name().lower() == "#94a3b8"
    checkbox.setChecked(True)
    qapp.processEvents()
    assert context.keywords.get(daily[0].id).enabled is True
    item = settings.keywords_table.item(settings._keyword_rows[daily[0].id], 0)
    assert item.foreground().color().name().lower() == "#0f172a"

    # Delete through the table button.
    settings._keyword_delete_buttons[daily[0].id].click()
    qapp.processEvents()
    assert context.keywords.get(daily[0].id) is None
    assert settings.keywords_table.rowCount() == 16
    assert settings.keyword_feedback.text() == tr("settings.keywords.status.deleted")
    assert settings.keyword_feedback.objectName() == "feedbackSuccess"


def test_settings_search_defaults_update_and_show_on_discover(window, context, qapp):
    window.navigate(5)
    qapp.processEvents()
    settings = window.pages[5]
    assert settings.target_combo.currentData() == "personal"
    assert settings.dedupe_check.isChecked()

    settings.target_combo.setCurrentIndex(settings.target_combo.findData("business"))
    qapp.processEvents()
    assert context.settings.get_search_defaults().target_account_type == "business"
    assert settings.saved_label.text() == context.translator.tr("common.saved")

    settings.dedupe_check.setChecked(False)
    qapp.processEvents()
    assert context.settings.get_search_defaults().deduplicate is False

    window.navigate(1)
    qapp.processEvents()
    discover = window.pages[1]
    tr = context.translator.tr
    assert discover.value_labels["target_type"].text() == tr("option.account_type.business")
    assert discover.value_labels["dedupe"].text() == tr("option.dedupe.off")

    # Switch language from the header: saved label resets and labels are English.
    window.lang_button.click()
    qapp.processEvents()
    assert settings.saved_label.text() == ""
    window.navigate(5)
    qapp.processEvents()
    assert settings.search_title.text() == "Default search settings"
    settings.target_combo.setCurrentIndex(settings.target_combo.findData("personal"))
    qapp.processEvents()
    assert settings.saved_label.text() == "Saved automatically"
    assert context.settings.get_search_defaults().target_account_type == "personal"


def test_settings_provider_and_database_cards(window, context, qapp):
    window.navigate(5)
    qapp.processEvents()
    settings = window.pages[5]
    tr = context.translator.tr

    assert settings.db_path_value.text() == str(context.paths.db_path)
    assert settings.provider_rows_layout.count() == 4
    badges = settings.provider_rows.findChildren(Badge)
    assert len(badges) == 8  # 4 capabilities x (authorization badge + support badge)
    assert [badge.text() for badge in badges if badge.text() == tr("common.unsupported")] == [
        tr("common.unsupported")
    ] * 4
    assert settings.provider_note.text() == tr("settings.provider.follow_note")
    assert settings.open_folder_button.text() == tr("settings.database.open_folder")
    assert settings.keyword_lang_combo.count() == 3
    assert settings.keyword_lang_combo.itemData(0) == ""
    assert settings.keyword_lang_combo.itemData(1) == "ar"
    assert settings.keyword_lang_combo.itemData(2) == "en"


# -------------------------------------------------------------------- visuals
def test_theme_stylesheet_and_icons_are_available(qapp):
    from app.ui.icons import make_icon, make_pixmap
    from app.ui.theme import APP_STYLESHEET

    assert "QPushButton#primaryButton" in APP_STYLESHEET
    assert "QFrame#card" in APP_STYLESHEET
    for name in ("dashboard", "search", "user-plus", "user-minus", "history", "settings", "globe", "warning"):
        pixmap = make_pixmap(name, "#0F172A", 18)
        assert not pixmap.isNull()
        assert pixmap.width() > 0
    assert not make_icon("dashboard").isNull()
