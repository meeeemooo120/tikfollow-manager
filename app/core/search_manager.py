"""Search Manager: orchestrates discovery across independent source adapters.

Pipeline per raw record (PRD section 6.3):

1. Validate the record type and normalise the username (lowercase, strip
   URL / ``@`` / invisible characters); invalid usernames are skipped.
2. Remove duplicates: in-run duplicates via :class:`DuplicateDetector`,
   persistent duplicates via the database unique constraint (existing rows
   are refreshed, never duplicated).
3. Apply the optional country filter.
4. Clean fields; anything unavailable stays ``None`` (never invented).
5. Classify the account type and compute the 0–100 relevance score.
6. Persist the account together with its source and discovery keyword.

The manager is UI-agnostic (synchronous, callback based) so it can run in a
Qt worker thread with an optional ``cancel_event`` and be tested headlessly.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select

from app.constants import (
    AdapterSkipReason,
    AuthorizationStatus,
    CapabilityName,
    SearchRunStatus,
    SettingKey,
)
from app.core.account_classifier import AccountClassifier
from app.core.duplicate_detector import DuplicateDetector
from app.core.scoring_engine import ScoringEngine, ScoringInput
from app.core.text_utils import canonical_profile_url, normalize_username
from app.database.database import Database
from app.database.models import DataSource, DiscoveredAccount, utcnow
from app.providers import build_runtime_adapters
from app.providers.base_provider import (
    BaseProvider,
    ProviderError,
    ProviderSearchError,
    RawAccountRecord,
    SearchRequest,
)
from app.services.keyword_service import KeywordService, detect_language, normalize_keyword
from app.services.settings_service import SettingsService

logger = logging.getLogger(__name__)

AdapterFactory = Callable[[], Sequence[BaseProvider]]
_MAX_ERRORS = 20
_COUNTRY_RE = re.compile(r"^[A-Za-z]{2,8}$")
_MAX_COUNT = 10**15


def _parse_iso(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


# --------------------------------------------------------------------- DTOs
@dataclass(frozen=True)
class SearchCriteria:
    """One search run configuration (defaults come from saved settings)."""

    keywords: tuple[str, ...] | None = None  # None → enabled DB keywords
    country: str = "all"
    target_account_type: str = "personal"
    field: str = "all"
    languages: tuple[str, ...] = ("ar", "en")
    deduplicate: bool = True


@dataclass(frozen=True)
class SearchProgress:
    """Structured progress snapshot emitted during a run (localised by the UI)."""

    phase: str = "starting"  # starting | searching | keyword_done | finished
    keyword_index: int = 0  # 1-based index of the keyword being searched
    keywords_completed: int = 0
    keyword_total: int = 0
    current_keyword: str | None = None
    current_provider: str | None = None
    results_received: int = 0
    inserted: int = 0
    updated: int = 0
    duplicates_skipped: int = 0
    invalid_skipped: int = 0
    filtered_out: int = 0


@dataclass
class SearchRunSummary:
    """Result of one discovery run; persisted as JSON for the next startup."""

    started_at: datetime
    finished_at: datetime | None = None
    status: str = SearchRunStatus.COMPLETED.value
    keywords_total: int = 0
    keywords_searched: int = 0
    adapters_used: list[str] = field(default_factory=list)
    adapters_skipped: dict[str, str] = field(default_factory=dict)
    results_received: int = 0
    inserted: int = 0
    updated: int = 0
    duplicates_skipped: int = 0
    invalid_skipped: int = 0
    filtered_out: int = 0
    errors: list[str] = field(default_factory=list)

    @property
    def processed_total(self) -> int:
        return (
            self.inserted
            + self.updated
            + self.duplicates_skipped
            + self.invalid_skipped
            + self.filtered_out
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "started_at": self.started_at.isoformat() if self.started_at else None,
            "finished_at": self.finished_at.isoformat() if self.finished_at else None,
            "status": self.status,
            "keywords_total": self.keywords_total,
            "keywords_searched": self.keywords_searched,
            "adapters_used": list(self.adapters_used),
            "adapters_skipped": dict(self.adapters_skipped),
            "results_received": self.results_received,
            "inserted": self.inserted,
            "updated": self.updated,
            "duplicates_skipped": self.duplicates_skipped,
            "invalid_skipped": self.invalid_skipped,
            "filtered_out": self.filtered_out,
            "errors": list(self.errors),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "SearchRunSummary":
        if not isinstance(data, dict):
            raise ValueError("Summary payload must be an object")
        started_at = _parse_iso(data.get("started_at"))
        if started_at is None:
            raise ValueError("Summary is missing started_at")
        return cls(
            started_at=started_at,
            finished_at=_parse_iso(data.get("finished_at")),
            status=str(data.get("status") or SearchRunStatus.COMPLETED.value),
            keywords_total=int(data.get("keywords_total") or 0),
            keywords_searched=int(data.get("keywords_searched") or 0),
            adapters_used=[str(item) for item in (data.get("adapters_used") or [])],
            adapters_skipped={
                str(key): str(value) for key, value in (data.get("adapters_skipped") or {}).items()
            },
            results_received=int(data.get("results_received") or 0),
            inserted=int(data.get("inserted") or 0),
            updated=int(data.get("updated") or 0),
            duplicates_skipped=int(data.get("duplicates_skipped") or 0),
            invalid_skipped=int(data.get("invalid_skipped") or 0),
            filtered_out=int(data.get("filtered_out") or 0),
            errors=[str(item) for item in (data.get("errors") or [])],
        )


@dataclass(frozen=True)
class _CleanedRecord:
    display_name: str | None
    bio: str | None
    country: str | None
    account_type_hint: str | None
    followers_count: int | None
    following_count: int | None
    profile_image_url: str | None
    observed_at: datetime | None


# ------------------------------------------------------------------ helpers
def adapter_skip_reason(adapter: BaseProvider) -> str | None:
    """Return why an adapter must not run discovery, or ``None`` if usable."""
    capability = adapter.capability(CapabilityName.DISCOVER_ACCOUNTS.value)
    if capability is None or not capability.is_supported:
        return AdapterSkipReason.UNSUPPORTED.value
    if capability.authorization_status != AuthorizationStatus.AUTHORIZED.value:
        return AdapterSkipReason.UNAUTHORIZED.value
    if not adapter.is_enabled():
        return AdapterSkipReason.DISABLED.value
    return None


def _clean_text(value: Any, max_length: int) -> str | None:
    if not isinstance(value, str):
        return None
    text = " ".join(value.split())
    if not text:
        return None
    return text[:max_length]


def _clean_country(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not _COUNTRY_RE.match(text):
        return None
    return text.upper()


def _clean_count(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if 0 <= value <= _MAX_COUNT else None
    if isinstance(value, float) and value.is_integer():
        integer = int(value)
        return integer if 0 <= integer <= _MAX_COUNT else None
    return None


def _clean_observed_at(value: Any) -> datetime | None:
    if not isinstance(value, datetime):
        return None
    if value.tzinfo is not None:
        return value.astimezone(timezone.utc).replace(tzinfo=None)
    return value


def _clean_record(raw: RawAccountRecord) -> _CleanedRecord:
    hint = raw.account_type.strip().lower() if isinstance(raw.account_type, str) else None
    if hint not in ("personal", "business"):
        hint = None
    return _CleanedRecord(
        display_name=_clean_text(raw.display_name, 160),
        bio=_clean_text(raw.bio, 1000),
        country=_clean_country(raw.country),
        account_type_hint=hint,
        followers_count=_clean_count(raw.followers_count),
        following_count=_clean_count(raw.following_count),
        profile_image_url=_clean_text(raw.profile_image_url, 500),
        observed_at=_clean_observed_at(raw.observed_at),
    )


# ------------------------------------------------------------- SearchManager
class SearchManager:
    def __init__(
        self,
        database: Database,
        settings: SettingsService | None = None,
        *,
        keyword_service: KeywordService | None = None,
        adapter_factory: AdapterFactory | None = None,
        classifier: AccountClassifier | None = None,
        scoring_engine: ScoringEngine | None = None,
        clock: Callable[[], datetime] = utcnow,
    ) -> None:
        self._db = database
        self._settings = settings or SettingsService(database)
        self._keywords = keyword_service or KeywordService(database)
        self._adapter_factory: AdapterFactory = adapter_factory or self._default_adapters
        self._classifier = classifier or AccountClassifier()
        self._scorer = scoring_engine or ScoringEngine()
        self._clock = clock

    # ------------------------------------------------------------ public API
    def build_criteria(self) -> SearchCriteria:
        """Build search criteria from the saved search defaults."""
        defaults = self._settings.get_search_defaults()
        return SearchCriteria(
            country=defaults.country,
            target_account_type=defaults.target_account_type,
            field=defaults.field,
            languages=defaults.languages,
            deduplicate=defaults.deduplicate,
        )

    def run(
        self,
        criteria: SearchCriteria | None = None,
        progress_cb: Callable[[SearchProgress], None] | None = None,
        cancel_event: Any | None = None,
    ) -> SearchRunSummary:
        """Execute one discovery run and persist everything it finds.

        ``cancel_event`` only needs an ``is_set()`` method (e.g.
        ``threading.Event``). Processed results are committed per
        keyword/adapter batch, so a cancelled run keeps what it already found.
        """
        started = self._clock()
        now = started
        criteria = criteria or self.build_criteria()
        country_filter = (criteria.country or "all").strip()
        country_filter = "all" if country_filter.lower() == "all" else country_filter.upper()
        if country_filter == "ALL":
            country_filter = "all"

        summary = SearchRunSummary(started_at=started)
        keyword_pairs = self._resolve_keywords(criteria)
        summary.keywords_total = len(keyword_pairs)

        def cancelled() -> bool:
            return cancel_event is not None and bool(cancel_event.is_set())

        def emit(progress: SearchProgress) -> None:
            if progress_cb is not None:
                progress_cb(progress)

        emit(SearchProgress(phase="starting", keyword_total=len(keyword_pairs)))

        usable: list[BaseProvider] = []
        for adapter in self._adapter_factory():
            reason = adapter_skip_reason(adapter)
            if reason is not None:
                summary.adapters_skipped[adapter.provider_name] = reason
            else:
                usable.append(adapter)
                summary.adapters_used.append(adapter.provider_name)

        detector = DuplicateDetector()
        successful_calls = 0
        completed_keywords = 0
        was_cancelled = False

        if keyword_pairs and usable:
            for keyword_index, (keyword, language) in enumerate(keyword_pairs, start=1):
                if cancelled():
                    was_cancelled = True
                    break
                for adapter in usable:
                    if cancelled():
                        was_cancelled = True
                        break
                    emit(
                        self._snapshot(
                            "searching",
                            summary,
                            keyword_index=keyword_index,
                            keywords_completed=completed_keywords,
                            keyword_total=len(keyword_pairs),
                            current_keyword=keyword,
                            current_provider=adapter.provider_name,
                        )
                    )
                    request = SearchRequest(
                        keyword=keyword,
                        language=language,
                        country=country_filter,
                        target_account_type=criteria.target_account_type,
                        field=criteria.field,
                        languages=criteria.languages,
                    )
                    try:
                        records = list(adapter.search(request) or [])
                        successful_calls += 1
                    except ProviderSearchError as exc:
                        self._add_error(summary, f"{adapter.provider_name}:{exc.code}")
                        continue
                    except ProviderError:
                        self._add_error(summary, f"{adapter.provider_name}:unsupported")
                        continue
                    except Exception:  # keep the run alive on unexpected adapter failures
                        logger.exception("Unexpected failure in adapter %s", adapter.provider_name)
                        self._add_error(summary, f"{adapter.provider_name}:unexpected")
                        continue

                    summary.results_received += len(records)
                    self._process_records(
                        records,
                        keyword=keyword,
                        criteria=criteria,
                        country_filter=country_filter,
                        adapter=adapter,
                        summary=summary,
                        detector=detector,
                        now=now,
                        cancel_event=cancel_event,
                    )
                    if cancelled():
                        was_cancelled = True
                        break
                if was_cancelled:
                    break
                completed_keywords += 1
                emit(
                    self._snapshot(
                        "keyword_done",
                        summary,
                        keyword_index=keyword_index,
                        keywords_completed=completed_keywords,
                        keyword_total=len(keyword_pairs),
                    )
                )

        summary.finished_at = self._clock()
        summary.keywords_searched = completed_keywords
        if was_cancelled:
            summary.status = SearchRunStatus.CANCELLED.value
        elif summary.errors and successful_calls == 0:
            summary.status = SearchRunStatus.FAILED.value
        else:
            summary.status = SearchRunStatus.COMPLETED.value

        self._persist_summary(summary)
        emit(
            self._snapshot(
                "finished",
                summary,
                keyword_index=completed_keywords,
                keywords_completed=completed_keywords,
                keyword_total=len(keyword_pairs),
            )
        )
        return summary

    def load_last_summary(self) -> SearchRunSummary | None:
        """Return the persisted summary of the previous run, if any."""
        raw = self._settings.get(SettingKey.DISCOVERY_LAST_RUN.value)
        if not raw:
            return None
        try:
            return SearchRunSummary.from_dict(json.loads(raw))
        except (ValueError, TypeError, KeyError, json.JSONDecodeError):
            logger.warning("Ignoring unreadable discovery.last_run setting")
            return None

    # ------------------------------------------------------------- internals
    def _default_adapters(self) -> list[BaseProvider]:
        file_path = self._settings.get(SettingKey.DISCOVERY_FILE_PATH.value) or None
        return build_runtime_adapters(file_path=file_path)

    def _resolve_keywords(self, criteria: SearchCriteria) -> list[tuple[str, str]]:
        if criteria.keywords is not None:
            pairs: list[tuple[str, str]] = []
            for raw_keyword in criteria.keywords:
                keyword = normalize_keyword(raw_keyword)
                if keyword:
                    pairs.append((keyword, detect_language(keyword)))
            return pairs
        rows = self._keywords.list_keywords(enabled_only=True)
        return [
            (row.keyword, row.language)
            for row in rows
            if not criteria.languages or row.language in criteria.languages
        ]

    @staticmethod
    def _snapshot(
        phase: str,
        summary: SearchRunSummary,
        *,
        keyword_index: int,
        keywords_completed: int,
        keyword_total: int,
        current_keyword: str | None = None,
        current_provider: str | None = None,
    ) -> SearchProgress:
        return SearchProgress(
            phase=phase,
            keyword_index=keyword_index,
            keywords_completed=keywords_completed,
            keyword_total=keyword_total,
            current_keyword=current_keyword,
            current_provider=current_provider,
            results_received=summary.results_received,
            inserted=summary.inserted,
            updated=summary.updated,
            duplicates_skipped=summary.duplicates_skipped,
            invalid_skipped=summary.invalid_skipped,
            filtered_out=summary.filtered_out,
        )

    @staticmethod
    def _add_error(summary: SearchRunSummary, error: str) -> None:
        if error not in summary.errors and len(summary.errors) < _MAX_ERRORS:
            summary.errors.append(error)

    def _persist_summary(self, summary: SearchRunSummary) -> None:
        try:
            self._settings.set(
                SettingKey.DISCOVERY_LAST_RUN.value,
                json.dumps(summary.to_dict(), ensure_ascii=False),
            )
        except Exception:  # pragma: no cover - persistence failure must not lose the summary
            logger.exception("Could not persist discovery.last_run")

    def _ensure_source(self, session, adapter: BaseProvider) -> DataSource:
        source = session.scalar(select(DataSource).where(DataSource.source_name == adapter.provider_name))
        if source is None:
            source = DataSource(
                source_name=adapter.provider_name,
                source_type=adapter.source_type,
                enabled=adapter.is_enabled(),
                authorization_status=adapter.authorization_status,
            )
            session.add(source)
            session.flush()
        return source

    def _score(
        self,
        *,
        username: str,
        display_name: str | None,
        bio: str | None,
        country: str | None,
        account_type: str | None,
        followers_count: int | None,
        following_count: int | None,
        profile_image_url: str | None,
        profile_url: str | None,
        discovery_keyword: str | None,
        observed_at: datetime,
        now: datetime,
        target_account_type: str,
    ) -> tuple[int, str]:
        result = self._scorer.score(
            ScoringInput(
                username=username,
                display_name=display_name,
                bio=bio,
                country=country,
                account_type=account_type,
                followers_count=followers_count,
                following_count=following_count,
                profile_image_url=profile_image_url,
                profile_url=profile_url,
                discovery_keyword=discovery_keyword,
                observed_at=observed_at,
                now=now,
                target_account_type=target_account_type,
            )
        )
        return result.score, result.classification

    def _process_records(
        self,
        records: list[RawAccountRecord],
        *,
        keyword: str,
        criteria: SearchCriteria,
        country_filter: str,
        adapter: BaseProvider,
        summary: SearchRunSummary,
        detector: DuplicateDetector,
        now: datetime,
        cancel_event: Any | None,
    ) -> None:
        if not records:
            return
        with self._db.session() as session:
            source = self._ensure_source(session, adapter)
            for raw in records:
                if cancel_event is not None and cancel_event.is_set():
                    break
                if not isinstance(raw, RawAccountRecord):
                    summary.invalid_skipped += 1
                    continue

                username = normalize_username(raw.username if isinstance(raw.username, str) else None)
                if username is None:
                    summary.invalid_skipped += 1
                    continue

                if criteria.deduplicate and detector.is_duplicate(username):
                    summary.duplicates_skipped += 1
                    continue
                detector.mark(username)

                cleaned = _clean_record(raw)
                if country_filter != "all" and cleaned.country != country_filter:
                    summary.filtered_out += 1
                    continue

                observed_at = cleaned.observed_at or now
                if observed_at > now:  # clamp future timestamps to the observation time
                    observed_at = now

                existing = session.scalar(
                    select(DiscoveredAccount).where(DiscoveredAccount.username == username)
                )
                profile_url = canonical_profile_url(username)

                if existing is None:
                    classification = self._classifier.classify(
                        cleaned.display_name, cleaned.bio, cleaned.account_type_hint
                    )
                    score, relevance = self._score(
                        username=username,
                        display_name=cleaned.display_name,
                        bio=cleaned.bio,
                        country=cleaned.country,
                        account_type=classification.account_type,
                        followers_count=cleaned.followers_count,
                        following_count=cleaned.following_count,
                        profile_image_url=cleaned.profile_image_url,
                        profile_url=profile_url,
                        discovery_keyword=keyword,
                        observed_at=observed_at,
                        now=now,
                        target_account_type=criteria.target_account_type,
                    )
                    account = DiscoveredAccount(
                        username=username,
                        display_name=cleaned.display_name,
                        profile_url=profile_url,
                        bio=cleaned.bio,
                        country=cleaned.country,
                        account_type=classification.account_type,
                        followers_count=cleaned.followers_count,
                        following_count=cleaned.following_count,
                        profile_image_url=cleaned.profile_image_url,
                        source_id=source.id,
                        discovery_keyword=keyword,
                        relevance_score=float(score),
                        classification=relevance,
                        first_seen_at=observed_at,
                        last_seen_at=observed_at,
                        created_at=now,
                        updated_at=now,
                    )
                    session.add(account)
                    session.flush()  # makes the row visible to later duplicates in this batch
                    summary.inserted += 1
                else:
                    merged_display = (
                        cleaned.display_name if cleaned.display_name is not None else existing.display_name
                    )
                    merged_bio = cleaned.bio if cleaned.bio is not None else existing.bio
                    merged_country = cleaned.country if cleaned.country is not None else existing.country
                    merged_followers = (
                        cleaned.followers_count
                        if cleaned.followers_count is not None
                        else existing.followers_count
                    )
                    merged_following = (
                        cleaned.following_count
                        if cleaned.following_count is not None
                        else existing.following_count
                    )
                    merged_image = (
                        cleaned.profile_image_url
                        if cleaned.profile_image_url is not None
                        else existing.profile_image_url
                    )
                    merged_profile_url = existing.profile_url or profile_url
                    merged_keyword = existing.discovery_keyword or keyword
                    hint = cleaned.account_type_hint or existing.account_type

                    classification = self._classifier.classify(merged_display, merged_bio, hint)
                    score, relevance = self._score(
                        username=username,
                        display_name=merged_display,
                        bio=merged_bio,
                        country=merged_country,
                        account_type=classification.account_type,
                        followers_count=merged_followers,
                        following_count=merged_following,
                        profile_image_url=merged_image,
                        profile_url=merged_profile_url,
                        discovery_keyword=merged_keyword,
                        observed_at=observed_at,
                        now=now,
                        target_account_type=criteria.target_account_type,
                    )

                    existing.display_name = merged_display
                    existing.profile_url = merged_profile_url
                    existing.bio = merged_bio
                    existing.country = merged_country
                    existing.account_type = classification.account_type
                    existing.followers_count = merged_followers
                    existing.following_count = merged_following
                    existing.profile_image_url = merged_image
                    existing.relevance_score = float(score)
                    existing.classification = relevance
                    existing.last_seen_at = max(existing.last_seen_at or observed_at, observed_at)
                    existing.updated_at = now
                    if existing.source_id is None:
                        existing.source_id = source.id
                    if not existing.discovery_keyword:
                        existing.discovery_keyword = keyword
                    summary.updated += 1


__all__ = [
    "SearchCriteria",
    "SearchManager",
    "SearchProgress",
    "SearchRunSummary",
    "adapter_skip_reason",
]
