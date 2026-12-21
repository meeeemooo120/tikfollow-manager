"""UI tests for the Discover page: running searches, results, filters, stop."""

from __future__ import annotations

import csv
import time
from datetime import datetime
from pathlib import Path

from app.constants import SettingKey
from app.providers.base_provider import (
    BaseProvider,
    ProviderCapabilitySpec,
    RawAccountRecord,
)
from app.ui.formatting import ltr_text
from app.ui.widgets import Badge

T0 = datetime(2026, 12, 21, 12, 0, 0)


def _write_accounts_csv(path: Path) -> Path:
    path.write_text(
        "username,display_name,bio,country,account_type,followers_count,following_count\n"
        '@Alice.FB,Alice,I follow back everyone 💙 Follow Back,SA,,"12,300",450\n'
        "bob.store,Bob Store,Business inquiries • Follow Back,EG,business,5600,\n"
        "carol_ar,كارول,فولو باك و تبادل المتابعة,SA,,1500,\n"
        "dave.minimal,,Follow for follow,,,,\n"
        "bad username!!,,Follow Back,,,,\n"
        "Alice.FB,,duplicate row Follow Back,,,,\n"
        "eve.coffee,Eve,coffee lover,,,,\n",
        encoding="utf-8",
    )
    return path


def _write_many_accounts_csv(path: Path, count: int = 55) -> Path:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "username",
                "display_name",
                "bio",
                "country",
                "account_type",
                "followers_count",
                "following_count",
                "profile_image_url",
            ]
        )
        for index in range(count):
            if index % 3 == 0:
                writer.writerow(
                    [
                        f"user{index:03d}",
                        f"User {index}",
                        "Follow Back",
                        "SA",
                        "personal",
                        100 + index,
                        50 + index,
                        f"https://img.example/{index}.jpg",
                    ]
                )
            else:
                writer.writerow([f"user{index:03d}", f"User {index}", "Follow Back", "", "", "", "", ""])
    return path


def _wait_for_search(qapp, page, timeout: float = 20.0) -> None:
    deadline = time.time() + timeout
    while page._running and time.time() < deadline:
        qapp.processEvents()
        time.sleep(0.01)
    cleanup_deadline = time.time() + 3.0
    while time.time() < cleanup_deadline:
        qapp.processEvents()
        worker = page._worker
        if worker is None or not worker.isRunning():
            break
        time.sleep(0.01)
    qapp.processEvents()
    assert not page._running, "search did not finish within the timeout"


class _SlowAdapter(BaseProvider):
    """Always succeeds slowly so the Stop button can be exercised."""

    provider_name = "slow_source"
    source_type = "test"
    authorization_status = "authorized"

    def __init__(self) -> None:
        self._capabilities = (
            ProviderCapabilitySpec(
                "discover_accounts",
                is_supported=True,
                authorization_status="authorized",
                verified_at=T0,
            ),
        )

    def is_enabled(self) -> bool:
        return True

    def capabilities(self) -> tuple[ProviderCapabilitySpec, ...]:
        return self._capabilities

    def search(self, request):
        time.sleep(0.12)
        return [RawAccountRecord(username="slow.user", bio="Follow Back")]


# ---------------------------------------------------------------------- tests
def test_run_search_from_local_file_updates_results_and_dashboard(window, context, qapp, tmp_path):
    window.resize(1360, 900)
    window.navigate(1)
    qapp.processEvents()
    page = window.pages[1]
    tr = context.translator.tr

    assert page.results_table.rowCount() == 0
    assert page.results_empty.isVisible()
    assert page.run_status_label.text() == tr("discover.run.status.idle")
    assert page.file_status_label.objectName() == "muted"

    csv_path = _write_accounts_csv(tmp_path / "accounts.csv")
    page.file_path_edit.setText(str(csv_path))
    page.file_path_edit.editingFinished.emit()
    qapp.processEvents()
    assert context.settings.get(SettingKey.DISCOVERY_FILE_PATH.value) == str(csv_path)
    assert page.file_status_label.objectName() == "feedbackSuccess"
    assert "كيلوبايت" in page.file_status_label.text()

    page.start_button.click()
    qapp.processEvents()
    _wait_for_search(qapp, page)

    summary = context.search.load_last_summary()
    assert summary is not None and summary.status == "completed"
    assert summary.inserted == 4
    assert summary.updated == 0
    assert summary.invalid_skipped == 1
    assert summary.duplicates_skipped >= 2  # repeated keyword hits for the same accounts
    assert summary.adapters_used == ["authorized_file_import"]
    assert summary.adapters_skipped == {"official_tiktok": "unsupported"}
    assert summary.errors == []

    assert not page.results_empty.isVisible()
    assert page.results_table.isVisible()
    assert page.results_table.rowCount() == 4
    assert page.results_summary.text() == tr("discover.results.showing", start=1, end=4, total=4)
    assert page.page_label.text() == tr("discover.results.page", current=1, total=1)
    assert page.pagination_widget.isVisible()
    assert page.start_button.isEnabled() and not page.stop_button.isEnabled()
    assert page.file_path_edit.isEnabled()
    assert page.run_status_label.objectName() == "feedbackSuccess"
    assert page.run_status_label.text() == tr(
        "discover.run.status.completed",
        keywords=15,
        received=summary.results_received,
        inserted=summary.inserted,
        updated=summary.updated,
        duplicates=summary.duplicates_skipped,
        invalid=summary.invalid_skipped,
        filtered=summary.filtered_out,
    )
    # Skipped sources are explained in the tooltip.
    assert tr("source.skip.unsupported") in page.run_status_label.toolTip()

    rows = context.accounts.list_discovered()
    assert rows.total == 4
    for row_index, item in enumerate(rows.items):
        assert page.results_table.item(row_index, 0).text() == ltr_text(f"@{item.username}")
        assert page.results_table.item(row_index, 2).text() == tr(
            f"option.account_type.{item.account_type or 'unknown'}"
        )
        assert page.results_table.item(row_index, 4).text() == str(int(item.relevance_score))
        badge = page.results_table.cellWidget(row_index, 5).findChild(Badge)
        assert badge.text() == tr(f"classification.{item.classification}")
        source_cell = page.results_table.item(row_index, 6)
        assert source_cell.text() == tr("source.authorized_file_import")
        assert item.discovery_keyword in source_cell.toolTip()

    usernames = {page.results_table.item(r, 0).text() for r in range(4)}
    assert usernames == {
        ltr_text("@alice.fb"),
        ltr_text("@bob.store"),
        ltr_text("@carol_ar"),
        ltr_text("@dave.minimal"),
    }

    index_by_username = {item.username: r for r, item in enumerate(rows.items)}
    alice = next(item for item in rows.items if item.username == "alice.fb")
    assert alice.classification == "high"
    assert alice.relevance_score == 94.0
    alice_row = index_by_username["alice.fb"]
    assert page.results_table.item(alice_row, 3).text() == "12,300"
    assert page.results_table.cellWidget(alice_row, 5).findChild(Badge).text() == tr("classification.high")

    bob = next(item for item in rows.items if item.username == "bob.store")
    assert bob.account_type == "business" and bob.classification == "medium" and bob.relevance_score == 79.0
    bob_row = index_by_username["bob.store"]
    assert page.results_table.item(bob_row, 2).text() == tr("option.account_type.business")

    carol = next(item for item in rows.items if item.username == "carol_ar")
    assert carol.classification == "high" and carol.relevance_score == 89.0

    dave = next(item for item in rows.items if item.username == "dave.minimal")
    assert dave.account_type == "personal" and dave.relevance_score == 71.0
    dave_row = index_by_username["dave.minimal"]
    # Unavailable data is shown as a dash, never invented.
    assert page.results_table.item(dave_row, 1).text() == "—"
    assert page.results_table.item(dave_row, 3).text() == "—"

    # Dashboard reflects the new rows on navigation.
    window.navigate(0)
    qapp.processEvents()
    dashboard = window.pages[0]
    assert dashboard.stat_cards["total_accounts"].value_label.text() == "4"
    assert dashboard.stat_cards["follow_back_accounts"].value_label.text() == "4"
    assert dashboard.stat_cards["high_relevance_accounts"].value_label.text() == "2"
    assert dashboard.last_value.text() != tr("dashboard.last_discovery.none")


def test_second_run_updates_existing_accounts_without_duplicates(window, context, qapp, tmp_path):
    window.navigate(1)
    qapp.processEvents()
    page = window.pages[1]
    csv_path = _write_accounts_csv(tmp_path / "accounts.csv")
    page.set_file_path(csv_path)

    page.start_search()
    qapp.processEvents()
    _wait_for_search(qapp, page)
    first = context.search.load_last_summary()
    assert first is not None and first.inserted == 4 and first.updated == 0

    modified = csv_path.read_text(encoding="utf-8").replace('"12,300"', '"20,000"')
    modified += "new.user,New User,Follow Back,SA,personal,100,50\n"
    csv_path.write_text(modified, encoding="utf-8")

    assert page.start_button.isEnabled()
    page.start_button.click()
    qapp.processEvents()
    _wait_for_search(qapp, page)

    second = context.search.load_last_summary()
    assert second is not None
    assert second.inserted == 1 and second.updated == 4
    assert context.accounts.list_discovered().total == 5
    alice = next(item for item in context.accounts.list_discovered().items if item.username == "alice.fb")
    assert alice.followers_count == 20000
    assert page.results_table.rowCount() == 5


def test_filter_and_pagination(window, context, qapp, tmp_path):
    window.navigate(1)
    qapp.processEvents()
    page = window.pages[1]
    tr = context.translator.tr
    csv_path = _write_many_accounts_csv(tmp_path / "many.csv")
    page.set_file_path(csv_path)

    page.start_search()
    qapp.processEvents()
    _wait_for_search(qapp, page)

    assert context.accounts.list_discovered().total == 55
    assert page.results_table.rowCount() == 50
    assert page.results_summary.text() == tr("discover.results.showing", start=1, end=50, total=55)
    assert page.page_label.text() == tr("discover.results.page", current=1, total=2)
    assert page.prev_button.isEnabled() is False and page.next_button.isEnabled() is True
    first_page_top = page.results_table.item(0, 0).text()

    page.next_button.click()
    qapp.processEvents()
    assert page.results_table.rowCount() == 5
    assert page.results_summary.text() == tr("discover.results.showing", start=51, end=55, total=55)
    assert page.page_label.text() == tr("discover.results.page", current=2, total=2)
    assert page.prev_button.isEnabled() is True and page.next_button.isEnabled() is False
    assert page.results_table.item(0, 0).text() != first_page_top

    page.prev_button.click()
    qapp.processEvents()
    assert page.results_table.rowCount() == 50
    assert page.results_table.item(0, 0).text() == first_page_top

    # Filter by classification (19 accounts have the complete profile → score 100).
    high_text = tr("classification.high")
    page.class_filter.setCurrentIndex(page.class_filter.findData("high"))
    qapp.processEvents()
    assert page.results_table.rowCount() == 19
    assert page.results_summary.text() == tr("discover.results.showing", start=1, end=19, total=19)
    for row in range(page.results_table.rowCount()):
        assert page.results_table.cellWidget(row, 5).findChild(Badge).text() == high_text
        assert page.results_table.item(row, 4).text() == "100"

    page.class_filter.setCurrentIndex(page.class_filter.findData("low"))
    qapp.processEvents()
    assert not page.results_table.isVisible()
    assert page.results_empty.isVisible()
    assert page.results_empty.title_label.text() == tr("discover.results.empty_filter.title")
    assert page.results_summary.text() == ""
    assert not page.pagination_widget.isVisible()

    page.class_filter.setCurrentIndex(page.class_filter.findData(""))
    qapp.processEvents()
    assert page.results_table.rowCount() == 50
    assert page.page_label.text() == tr("discover.results.page", current=1, total=2)


def test_failed_search_without_file_and_english_retranslation(window, context, qapp, tmp_path):
    window.navigate(1)
    qapp.processEvents()
    page = window.pages[1]
    tr = context.translator.tr

    page.start_button.click()
    qapp.processEvents()
    _wait_for_search(qapp, page)

    summary = context.search.load_last_summary()
    assert summary is not None and summary.status == "failed"
    assert summary.errors == ["authorized_file_import:file_not_selected"]
    assert page.run_status_label.objectName() == "feedbackError"
    assert page.run_status_label.text() == tr(
        "discover.run.status.failed", error=tr("provider_error.file_not_selected")
    )
    assert tr("source.skip.unsupported") in page.run_status_label.toolTip()
    assert context.accounts.list_discovered().total == 0
    assert page.results_empty.isVisible()

    # English retranslation of every dynamic element.
    window.lang_button.click()
    qapp.processEvents()
    tr_en = context.translator.tr
    assert page.run_title.text() == "Run search"
    assert page.run_status_label.text() == tr_en(
        "discover.run.status.failed", error=tr_en("provider_error.file_not_selected")
    )
    assert page.file_status_label.text() == tr_en("discover.run.file_none")
    assert page.results_empty.title_label.text() == "No discovered accounts yet"
    assert page.class_filter.itemText(0) == "All classifications"
    assert page.results_table.horizontalHeaderItem(0).text() == "Username"
    assert page.sources_table.item(0, 0).text() == "Official TikTok connector"

    # A missing path is reported immediately after editing.
    page.file_path_edit.setText(str(tmp_path / "missing.csv"))
    page.file_path_edit.editingFinished.emit()
    qapp.processEvents()
    assert page.file_status_label.objectName() == "feedbackError"
    assert page.file_status_label.text() == tr_en("discover.run.file_missing")
    assert context.settings.get(SettingKey.DISCOVERY_FILE_PATH.value) == str(tmp_path / "missing.csv")


def test_stop_button_cancels_running_search(window, context, qapp):
    context.search._adapter_factory = lambda: [_SlowAdapter()]
    window.navigate(1)
    qapp.processEvents()
    page = window.pages[1]

    page.start_button.click()
    qapp.processEvents()
    assert page._running is True
    assert page.start_button.isEnabled() is False
    assert page.stop_button.isEnabled() is True
    assert page.file_path_edit.isEnabled() is False
    assert page.browse_button.isEnabled() is False
    assert page.class_filter.isEnabled() is False
    assert page.run_status_label.objectName() == "muted"

    deadline = time.time() + 5
    while time.time() < deadline and context.accounts.list_discovered().total < 1:
        qapp.processEvents()
        time.sleep(0.01)
    assert context.accounts.list_discovered().total >= 1

    page.stop_button.click()
    qapp.processEvents()
    assert page.stop_button.isEnabled() is False
    _wait_for_search(qapp, page)

    summary = context.search.load_last_summary()
    assert summary is not None and summary.status == "cancelled"
    assert summary.inserted == 1 and summary.keywords_searched < 15
    assert page.start_button.isEnabled() is True and page.stop_button.isEnabled() is False
    assert page.file_path_edit.isEnabled() is True and page.class_filter.isEnabled() is True
    assert page.run_status_label.text() == context.translator.tr(
        "discover.run.status.cancelled", inserted=summary.inserted, updated=summary.updated
    )
    assert page.results_table.rowCount() == 1


def test_browse_dialog_selects_and_persists_file(window, context, qapp, tmp_path, monkeypatch):
    window.navigate(1)
    qapp.processEvents()
    page = window.pages[1]
    csv_path = _write_accounts_csv(tmp_path / "picked.csv")
    captured: dict[str, str] = {}

    def fake_dialog(parent, caption, directory, file_filter):
        captured["caption"] = caption
        captured["filter"] = file_filter
        return str(csv_path), file_filter

    monkeypatch.setattr("app.ui.discover.QFileDialog.getOpenFileName", staticmethod(fake_dialog))

    page.browse_button.click()
    qapp.processEvents()

    assert page.file_path_edit.text() == str(csv_path)
    assert context.settings.get(SettingKey.DISCOVERY_FILE_PATH.value) == str(csv_path)
    assert page.file_status_label.objectName() == "feedbackSuccess"
    assert "csv" in captured["filter"] and "json" in captured["filter"]
    assert captured["caption"] == context.translator.tr("discover.run.file_label")


def test_start_without_enabled_keywords_explains_why(window, context, qapp, tmp_path):
    for keyword in context.keywords.list_keywords():
        context.keywords.set_enabled(keyword.id, False)
    window.navigate(1)
    qapp.processEvents()
    page = window.pages[1]
    page.set_file_path(_write_accounts_csv(tmp_path / "accounts.csv"))

    page.start_search()
    qapp.processEvents()
    _wait_for_search(qapp, page)

    summary = context.search.load_last_summary()
    assert summary is not None and summary.keywords_total == 0 and summary.status == "completed"
    assert page.run_status_label.text() == context.translator.tr("discover.run.status.no_keywords")
    assert page.run_status_label.objectName() == "muted"
    assert context.accounts.list_discovered().total == 0
    assert page.results_empty.isVisible()
