"""Search Manager tests: pipeline, dedupe, filtering, errors, cancellation."""

from __future__ import annotations

import json
import threading
from datetime import datetime, timedelta

from sqlalchemy import select

from app.constants import APPROVED_KEYWORDS, SettingKey
from app.core.scoring_engine import ScoringEngine, ScoringInput
from app.core.search_manager import (
    SearchCriteria,
    SearchManager,
    SearchProgress,
    SearchRunSummary,
    adapter_skip_reason,
)
from app.database.models import DataSource, DiscoveredAccount
from app.providers import OfficialTikTokProvider
from app.providers.base_provider import (
    BaseProvider,
    ProviderCapabilitySpec,
    ProviderSearchError,
    RawAccountRecord,
    SearchRequest,
)

T0 = datetime(2026, 12, 21, 12, 0, 0)


class FakeAdapter(BaseProvider):
    """Configurable in-memory adapter for exercising the Search Manager."""

    def __init__(
        self,
        name: str = "fake_source",
        *,
        source_type: str = "test",
        results: dict[str, list[RawAccountRecord]] | None = None,
        supported: bool = True,
        enabled: bool = True,
        authorized: bool = True,
        error_code: str | None = None,
        crash: bool = False,
        on_search=None,
    ) -> None:
        self.provider_name = name
        self.source_type = source_type
        self._supported = supported
        self._enabled = enabled
        self.authorization_status = (
            "authorized" if (supported and authorized) else "not_authorized"
        )
        self._capabilities = (
            ProviderCapabilitySpec(
                capability_name="discover_accounts",
                is_supported=supported,
                authorization_status=self.authorization_status,
                verified_at=T0 if supported else None,
            ),
        )
        self.results = results or {}
        self.error_code = error_code
        self.crash = crash
        self.on_search = on_search
        self.calls: list[SearchRequest] = []

    def is_enabled(self) -> bool:
        return self._enabled

    def capabilities(self) -> tuple[ProviderCapabilitySpec, ...]:
        return self._capabilities

    def search(self, request: SearchRequest):
        self.calls.append(request)
        if self.on_search is not None:
            self.on_search(request, len(self.calls))
        if self.error_code:
            raise ProviderSearchError(self.error_code, "simulated adapter error")
        if self.crash:
            raise RuntimeError("simulated adapter crash")
        if "*" in self.results:
            return list(self.results["*"])
        return list(self.results.get(request.keyword, []))


def _manager(context, *adapters, clock=None) -> SearchManager:
    return SearchManager(
        context.database,
        context.settings,
        keyword_service=context.keywords,
        adapter_factory=lambda: list(adapters),
        clock=clock or (lambda: T0),
    )


def _accounts(context) -> list[DiscoveredAccount]:
    with context.database.session() as session:
        return list(
            session.scalars(select(DiscoveredAccount).order_by(DiscoveredAccount.username))
        )


# ------------------------------------------------------------------- pipeline
def test_run_processes_valid_records_classifies_scores_and_persists(context):
    adapter = FakeAdapter(
        results={
            "Follow Back": [
                RawAccountRecord(
                    username="@Alice.FB",
                    display_name="Alice",
                    bio="I follow back  everyone 💙",
                    country="sa",
                    followers_count=1200,
                    following_count=300,
                    profile_image_url="https://img.example/a.jpg",
                ),
                RawAccountRecord(
                    username="https://www.tiktok.com/@bob.store?x=1",
                    display_name="Bob Store",
                    bio="Best prices - order now",
                    country="EG",
                    followers_count=50,
                ),
                RawAccountRecord(username="invalid name!!", bio="Follow Back"),
                RawAccountRecord(username="alice.fb", bio="duplicate row"),
                RawAccountRecord(
                    username="carol_ar",
                    display_name="كارول",
                    bio="فولو باك و تبادل المتابعة",
                    country="SA",
                ),
            ]
        }
    )
    manager = _manager(context, adapter)
    progress: list[SearchProgress] = []

    summary = manager.run(SearchCriteria(keywords=("Follow Back",)), progress_cb=progress.append)

    assert summary.status == "completed"
    assert summary.keywords_total == 1 and summary.keywords_searched == 1
    assert summary.results_received == 5
    assert (
        summary.inserted,
        summary.updated,
        summary.duplicates_skipped,
        summary.invalid_skipped,
        summary.filtered_out,
    ) == (3, 0, 1, 1, 0)
    assert summary.processed_total == summary.results_received == 5
    assert summary.adapters_used == ["fake_source"]
    assert summary.adapters_skipped == {}
    assert summary.errors == []

    # Progress phases and snapshot contents.
    assert [item.phase for item in progress] == ["starting", "searching", "keyword_done", "finished"]
    assert progress[0].keyword_total == 1
    assert progress[1].current_keyword == "Follow Back" and progress[1].keyword_index == 1
    assert progress[2].keywords_completed == 1
    assert progress[3].keywords_completed == 1 and progress[3].inserted == 3

    rows = {row.username: row for row in _accounts(context)}
    assert set(rows) == {"alice.fb", "bob.store", "carol_ar"}

    alice = rows["alice.fb"]
    assert alice.display_name == "Alice"
    assert alice.bio == "I follow back everyone 💙"  # whitespace collapsed, data preserved
    assert alice.profile_url == "https://www.tiktok.com/@alice.fb"  # canonical URL from username
    assert alice.country == "SA"
    assert alice.account_type == "personal"  # estimated from the bio (no business signals)
    assert alice.followers_count == 1200 and alice.following_count == 300
    assert alice.profile_image_url == "https://img.example/a.jpg"
    assert alice.discovery_keyword == "Follow Back"
    assert alice.source_id is not None
    assert alice.relevance_score == 100.0 and alice.classification == "high"
    assert alice.first_seen_at == T0 and alice.last_seen_at == T0
    assert alice.created_at == T0 and alice.updated_at == T0

    bob = rows["bob.store"]
    assert bob.display_name == "Bob Store"
    assert bob.account_type == "business"  # "store" + "order now" signals
    assert bob.following_count is None and bob.profile_image_url is None  # stays null
    assert bob.source_id == alice.source_id
    with context.database.session() as session:
        source = session.get(DataSource, bob.source_id)
        assert source is not None
        assert source.source_name == "fake_source"
        assert source.source_type == "test"
        assert source.enabled is True

    expected_bob = ScoringEngine().score(
        ScoringInput(
            username="bob.store",
            display_name="Bob Store",
            bio="Best prices - order now",
            country="EG",
            account_type="business",
            followers_count=50,
            profile_url="https://www.tiktok.com/@bob.store",
            discovery_keyword="Follow Back",
            observed_at=T0,
            now=T0,
            target_account_type="personal",
        )
    )
    assert bob.relevance_score == float(expected_bob.score)
    assert bob.classification == expected_bob.classification

    carol = rows["carol_ar"]
    assert carol.display_name == "كارول" and carol.country == "SA"
    assert carol.account_type == "personal"
    assert carol.followers_count is None
    expected_carol = ScoringEngine().score(
        ScoringInput(
            username="carol_ar",
            display_name="كارول",
            bio="فولو باك و تبادل المتابعة",
            country="SA",
            account_type="personal",
            profile_url="https://www.tiktok.com/@carol_ar",
            discovery_keyword="Follow Back",
            observed_at=T0,
            now=T0,
            target_account_type="personal",
        )
    )
    assert carol.relevance_score == float(expected_carol.score)
    assert carol.classification == expected_carol.classification

    # Summary is persisted for the next startup.
    persisted = manager.load_last_summary()
    assert persisted is not None
    assert persisted.to_dict() == summary.to_dict()


def test_missing_fields_are_never_invented(context):
    adapter = FakeAdapter(results={"coffee": [RawAccountRecord(username="dave1")]})
    summary = _manager(context, adapter).run(SearchCriteria(keywords=("coffee",)))

    assert summary.inserted == 1 and summary.errors == []
    dave = _accounts(context)[0]
    assert dave.username == "dave1"
    assert dave.display_name is None and dave.bio is None and dave.country is None
    assert dave.account_type is None  # Unknown, not guessed
    assert dave.followers_count is None and dave.following_count is None
    assert dave.profile_image_url is None
    assert dave.profile_url == "https://www.tiktok.com/@dave1"  # derived canonical link
    assert dave.source_id is not None and dave.discovery_keyword == "coffee"
    # 5 (readable username) + 5 (derived canonical profile URL) + 10 (fresh observation).
    assert dave.relevance_score == 20.0
    assert dave.classification == "unsuitable"
    assert dave.first_seen_at == T0


def test_existing_account_is_refreshed_not_duplicated_and_keeps_first_seen(context):
    clock = {"now": T0}
    first_adapter = FakeAdapter(
        results={"coffee": [RawAccountRecord(username="alice.fb", bio="coffee lover", followers_count=10)]}
    )
    first = _manager(context, first_adapter, clock=lambda: clock["now"]).run(
        SearchCriteria(keywords=("coffee",))
    )
    assert (first.inserted, first.updated) == (1, 0)
    original = _accounts(context)[0]
    assert original.display_name is None and original.account_type == "personal"
    original_score = original.relevance_score

    clock["now"] = T0 + timedelta(days=2)
    second_adapter = FakeAdapter(
        results={
            "Follow Back": [
                RawAccountRecord(
                    username="ALICE.FB",
                    display_name="Alice",
                    bio="Follow Back 💙",
                    followers_count=500,
                    country="SA",
                ),
                RawAccountRecord(username="newbie", bio="Follow Back"),
            ]
        }
    )
    second = _manager(context, second_adapter, clock=lambda: clock["now"]).run(
        SearchCriteria(keywords=("Follow Back",))
    )

    assert second.status == "completed"
    assert (second.inserted, second.updated, second.duplicates_skipped) == (1, 1, 0)
    rows = {row.username: row for row in _accounts(context)}
    assert set(rows) == {"alice.fb", "newbie"}
    alice = rows["alice.fb"]
    assert alice.display_name == "Alice"
    assert alice.bio == "Follow Back 💙"
    assert alice.followers_count == 500 and alice.country == "SA"
    assert alice.first_seen_at == T0  # preserved
    assert alice.last_seen_at == T0 + timedelta(days=2)
    assert alice.created_at == T0
    assert alice.updated_at == T0 + timedelta(days=2)
    assert alice.discovery_keyword == "coffee"  # first discovery provenance kept
    assert alice.relevance_score is not None and original_score is not None
    assert alice.relevance_score > original_score

    expected = ScoringEngine().score(
        ScoringInput(
            username="alice.fb",
            display_name="Alice",
            bio="Follow Back 💙",
            country="SA",
            account_type="personal",
            followers_count=500,
            profile_url="https://www.tiktok.com/@alice.fb",
            discovery_keyword="coffee",
            observed_at=T0 + timedelta(days=2),
            now=T0 + timedelta(days=2),
            target_account_type="personal",
        )
    )
    assert alice.relevance_score == float(expected.score)
    assert alice.classification == expected.classification


def test_null_fields_in_later_records_do_not_erase_existing_data(context):
    rich = RawAccountRecord(
        username="keeper",
        display_name="Keeper",
        bio="Follow Back",
        country="SA",
        followers_count=1000,
        following_count=200,
        profile_image_url="https://img.example/k.jpg",
    )
    _manager(context, FakeAdapter(results={"Follow Back": [rich]})).run(
        SearchCriteria(keywords=("Follow Back",))
    )
    before = _accounts(context)[0]
    score_before = before.relevance_score

    summary = _manager(
        context, FakeAdapter(results={"Follow Back": [RawAccountRecord(username="keeper")]})
    ).run(SearchCriteria(keywords=("Follow Back",)))

    assert (summary.inserted, summary.updated) == (0, 1)
    after = _accounts(context)[0]
    assert after.display_name == "Keeper" and after.bio == "Follow Back" and after.country == "SA"
    assert after.followers_count == 1000 and after.following_count == 200
    assert after.profile_image_url == "https://img.example/k.jpg"
    assert after.account_type == before.account_type
    assert after.relevance_score == score_before


def test_deduplicate_flag_controls_in_run_duplicates(context):
    records = [
        RawAccountRecord(username="dup.user", bio="Follow Back"),
        RawAccountRecord(username="@DUP.USER", bio="Follow Back"),
    ]

    summary_on = _manager(
        context, FakeAdapter(results={"Follow Back": records})
    ).run(SearchCriteria(keywords=("Follow Back",), deduplicate=True))
    assert (summary_on.inserted, summary_on.updated, summary_on.duplicates_skipped) == (1, 0, 1)
    assert len(_accounts(context)) == 1

    # With dedupe disabled the duplicate is processed again as an update, but the
    # database still holds exactly one row (username is unique).
    summary_off = _manager(
        context, FakeAdapter(results={"Follow Back": records})
    ).run(SearchCriteria(keywords=("Follow Back",), deduplicate=False))
    assert (summary_off.inserted, summary_off.updated, summary_off.duplicates_skipped) == (0, 2, 0)
    assert len(_accounts(context)) == 1


# ------------------------------------------------------------ adapter gating
def test_unsupported_and_disabled_adapters_are_skipped(context):
    official = OfficialTikTokProvider()
    disabled = FakeAdapter("disabled_src", enabled=False)
    unsupported = FakeAdapter("unsupported_src", supported=False)
    usable = FakeAdapter(
        "usable_src",
        results={"Follow Back": [RawAccountRecord(username="ok.user", bio="Follow Back")]},
    )

    summary = _manager(context, official, disabled, unsupported, usable).run(
        SearchCriteria(keywords=("Follow Back",))
    )

    assert summary.status == "completed"
    assert summary.adapters_used == ["usable_src"]
    assert summary.adapters_skipped == {
        "official_tiktok": "unsupported",
        "disabled_src": "disabled",
        "unsupported_src": "unsupported",
    }
    assert summary.errors == [] and summary.inserted == 1
    assert disabled.calls == [] and unsupported.calls == []
    assert [row.username for row in _accounts(context)] == ["ok.user"]
    assert adapter_skip_reason(official) == "unsupported"
    assert adapter_skip_reason(disabled) == "disabled"
    assert adapter_skip_reason(usable) is None


def test_errors_are_recorded_and_run_fails_when_no_source_succeeds(context):
    official = OfficialTikTokProvider()
    broken = FakeAdapter("file_like", error_code="file_not_selected")
    manager = _manager(context, official, broken)

    summary = manager.run()  # default criteria → all 15 enabled keywords

    assert summary.keywords_total == 15
    assert summary.status == "failed"
    assert summary.errors == ["file_like:file_not_selected"]  # repeated errors are deduplicated
    assert summary.adapters_used == ["file_like"]
    assert summary.adapters_skipped == {"official_tiktok": "unsupported"}
    assert summary.inserted == 0 and summary.results_received == 0
    assert _accounts(context) == []
    assert len(broken.calls) == 15
    persisted = manager.load_last_summary()
    assert persisted is not None
    assert persisted.status == "failed" and persisted.errors == ["file_like:file_not_selected"]


def test_partial_adapter_error_does_not_discard_good_results(context):
    good = FakeAdapter(
        "good_src", results={"Follow Back": [RawAccountRecord(username="good.user", bio="Follow Back")]}
    )
    broken = FakeAdapter("broken_src", error_code="read_error")

    summary = _manager(context, good, broken).run(SearchCriteria(keywords=("Follow Back",)))

    assert summary.status == "completed"
    assert summary.errors == ["broken_src:read_error"]
    assert summary.inserted == 1
    assert [row.username for row in _accounts(context)] == ["good.user"]


def test_unexpected_adapter_exception_is_contained(context):
    good = FakeAdapter(
        "good_src", results={"Follow Back": [RawAccountRecord(username="good.user", bio="Follow Back")]}
    )
    summary = _manager(context, FakeAdapter("crash_src", crash=True), good).run(
        SearchCriteria(keywords=("Follow Back",))
    )
    assert summary.status == "completed"
    assert summary.errors == ["crash_src:unexpected"]
    assert summary.inserted == 1

    only_crash = _manager(context, FakeAdapter("crash_src", crash=True)).run(
        SearchCriteria(keywords=("Follow Back",))
    )
    assert only_crash.status == "failed"
    assert only_crash.errors == ["crash_src:unexpected"]


def test_no_usable_adapters_or_keywords_completes_without_errors(context):
    official_only = _manager(context, OfficialTikTokProvider())
    summary = official_only.run(SearchCriteria(keywords=("Follow Back",)))
    assert summary.status == "completed"
    assert summary.adapters_used == []
    assert summary.adapters_skipped == {"official_tiktok": "unsupported"}
    assert summary.errors == []
    assert summary.results_received == 0 and summary.inserted == 0

    adapter = FakeAdapter()
    summary_empty = _manager(context, adapter).run(SearchCriteria(keywords=()))
    assert summary_empty.keywords_total == 0
    assert summary_empty.status == "completed"
    assert adapter.calls == []


# -------------------------------------------------------------------- filters
def test_country_filter_excludes_other_and_unknown_countries(context):
    records = [
        RawAccountRecord(username="sa.user", bio="Follow Back", country="sa"),
        RawAccountRecord(username="eg.user", bio="Follow Back", country="EG"),
        RawAccountRecord(username="unknown.user", bio="Follow Back"),
    ]
    summary = _manager(context, FakeAdapter(results={"Follow Back": records})).run(
        SearchCriteria(keywords=("Follow Back",), country="sa")
    )
    assert (summary.inserted, summary.filtered_out) == (1, 2)
    assert [row.username for row in _accounts(context)] == ["sa.user"]


def test_all_countries_keeps_records_with_or_without_country(context):
    records = [
        RawAccountRecord(username="sa.user", bio="Follow Back", country="SA"),
        RawAccountRecord(username="unknown.user", bio="Follow Back"),
    ]
    summary = _manager(context, FakeAdapter(results={"Follow Back": records})).run(
        SearchCriteria(keywords=("Follow Back",), country="all")
    )
    assert (summary.inserted, summary.filtered_out) == (2, 0)


# ------------------------------------------------------------------- keywords
def test_default_criteria_uses_enabled_keywords_languages_and_saved_defaults(context):
    adapter = FakeAdapter()
    manager = _manager(context, adapter)

    summary = manager.run()
    assert summary.keywords_total == 15
    assert [call.keyword for call in adapter.calls] == [keyword for keyword, _ in APPROVED_KEYWORDS]
    for call, (keyword, language) in zip(adapter.calls, APPROVED_KEYWORDS):
        assert call.language == language
        assert call.country == "all" and call.target_account_type == "personal" and call.field == "all"
    assert summary.processed_total == 0

    first = context.keywords.list_keywords()[0]
    context.keywords.set_enabled(first.id, False)
    adapter.calls.clear()
    assert manager.run().keywords_total == 14
    assert len(adapter.calls) == 14
    assert first.keyword not in [call.keyword for call in adapter.calls]

    adapter.calls.clear()
    summary_english = manager.run(SearchCriteria(languages=("en",)))
    assert summary_english.keywords_total == 7
    assert {call.language for call in adapter.calls} == {"en"}

    context.keywords.set_enabled(first.id, True)
    context.settings.set_target_account_type("business")
    context.settings.set_search_deduplicate(False)
    adapter.calls.clear()
    manager.run()
    assert len(adapter.calls) == 15
    assert {call.target_account_type for call in adapter.calls} == {"business"}
    criteria = manager.build_criteria()
    assert criteria.target_account_type == "business"
    assert criteria.deduplicate is False

    # Explicit keywords override the database list.
    adapter.calls.clear()
    explicit = manager.run(SearchCriteria(keywords=("  Follow   Back ", "فولو باك", "   ")))
    assert explicit.keywords_total == 2
    assert [call.keyword for call in adapter.calls] == ["Follow Back", "فولو باك"]


# ---------------------------------------------------------------- cancellation
def test_cancellation_stops_run_and_keeps_processed_results(context):
    cancel_event = threading.Event()
    first = RawAccountRecord(username="first.user", bio="Follow Back")
    second = RawAccountRecord(username="second.user", bio="F4F")

    def cancel_on_second_keyword(request: SearchRequest, _call_number: int) -> None:
        if request.keyword == "F4F":
            cancel_event.set()

    adapter = FakeAdapter(
        results={"Follow Back": [first], "F4F": [second]}, on_search=cancel_on_second_keyword
    )
    progress: list[SearchProgress] = []

    summary = _manager(context, adapter).run(
        SearchCriteria(keywords=("Follow Back", "F4F")),
        progress_cb=progress.append,
        cancel_event=cancel_event,
    )

    assert summary.status == "cancelled"
    assert summary.keywords_total == 2 and summary.keywords_searched == 1
    assert summary.inserted == 1 and summary.updated == 0
    assert [row.username for row in _accounts(context)] == ["first.user"]
    assert len(adapter.calls) == 2  # second keyword started, then cancellation stopped processing
    assert progress[-1].phase == "finished"
    assert summary.finished_at is not None


def test_pre_cancelled_run_does_nothing(context):
    cancel_event = threading.Event()
    cancel_event.set()
    adapter = FakeAdapter(results={"Follow Back": [RawAccountRecord(username="never.user", bio="Follow Back")]})

    summary = _manager(context, adapter).run(
        SearchCriteria(keywords=("Follow Back", "F4F")), cancel_event=cancel_event
    )

    assert summary.status == "cancelled"
    assert summary.keywords_searched == 0
    assert summary.inserted == 0 and adapter.calls == []
    assert _accounts(context) == []


# ------------------------------------------------------------ persistence
def test_load_last_summary_handles_missing_invalid_and_valid_values(context):
    manager = _manager(context)
    assert manager.load_last_summary() is None

    context.settings.set(SettingKey.DISCOVERY_LAST_RUN.value, "not json")
    assert manager.load_last_summary() is None

    context.settings.set(SettingKey.DISCOVERY_LAST_RUN.value, json.dumps({"status": "completed"}))
    assert manager.load_last_summary() is None

    summary = SearchRunSummary(
        started_at=T0,
        finished_at=T0,
        status="completed",
        keywords_total=3,
        keywords_searched=2,
        adapters_used=["a"],
        adapters_skipped={"b": "unsupported"},
        results_received=5,
        inserted=1,
        updated=2,
        duplicates_skipped=1,
        invalid_skipped=0,
        filtered_out=1,
        errors=["x:y"],
    )
    context.settings.set(SettingKey.DISCOVERY_LAST_RUN.value, json.dumps(summary.to_dict()))
    loaded = manager.load_last_summary()
    assert loaded is not None
    assert loaded.to_dict() == summary.to_dict()


# ---------------------------------------------------- real default adapters
def test_default_factory_uses_saved_file_path_and_skips_official(context, tmp_path):
    manager = SearchManager(
        context.database, context.settings, keyword_service=context.keywords, clock=lambda: T0
    )

    # No file chosen yet: the official connector is skipped and the file source
    # reports a configuration error instead of inventing results.
    summary = manager.run()
    assert summary.adapters_used == ["authorized_file_import"]
    assert summary.adapters_skipped == {"official_tiktok": "unsupported"}
    assert summary.status == "failed"
    assert summary.errors == ["authorized_file_import:file_not_selected"]
    assert _accounts(context) == []

    csv_path = tmp_path / "accounts.csv"
    csv_path.write_text(
        "username,display_name,bio,country,followers_count\n"
        '@Real.User,Real User,Follow Back,SA,"1,200"\n'
        "other.user,Normal,hello,EG,10\n",
        encoding="utf-8",
    )
    context.settings.set(SettingKey.DISCOVERY_FILE_PATH.value, str(csv_path))

    summary = manager.run()
    assert summary.status == "completed"
    assert summary.adapters_used == ["authorized_file_import"]
    assert summary.adapters_skipped == {"official_tiktok": "unsupported"}
    assert summary.errors == []
    assert summary.inserted == 1
    rows = _accounts(context)
    assert len(rows) == 1
    assert rows[0].username == "real.user"
    assert rows[0].followers_count == 1200
    assert rows[0].classification == "high"
    assert rows[0].discovery_keyword == "Follow Back"
    with context.database.session() as session:
        source = session.get(DataSource, rows[0].source_id)
        assert source is not None and source.source_name == "authorized_file_import"
