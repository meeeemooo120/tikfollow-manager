"""Shared constants and enumerations for TikFollow Manager.

Centralising these values keeps the database constraints, the services and
the UI aligned with the single source of truth defined in the PRD.
"""

from __future__ import annotations

from enum import StrEnum


class Language(StrEnum):
    ARABIC = "ar"
    ENGLISH = "en"


SUPPORTED_LANGUAGES: tuple[str, ...] = (Language.ARABIC.value, Language.ENGLISH.value)
RTL_LANGUAGES: frozenset[str] = frozenset({Language.ARABIC.value})


class KeywordLanguage(StrEnum):
    ARABIC = "ar"
    ENGLISH = "en"


KEYWORD_LANGUAGES: tuple[str, ...] = ("ar", "en")


class AccountType(StrEnum):
    """Reliable account types. ``None`` in the database means Unknown."""

    PERSONAL = "personal"
    BUSINESS = "business"


ACCOUNT_TYPES: tuple[str, ...] = (AccountType.PERSONAL.value, AccountType.BUSINESS.value)
TARGET_ACCOUNT_TYPE_OPTIONS: tuple[str, ...] = ("personal", "business", "any")


class RelevanceClass(StrEnum):
    """Relevance classification derived from the 0-100 relevance score."""

    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
    UNSUITABLE = "unsuitable"


RELEVANCE_CLASSES: tuple[str, ...] = tuple(item.value for item in RelevanceClass)


class OperationType(StrEnum):
    FOLLOW = "follow"
    UNFOLLOW = "unfollow"


OPERATION_TYPES: tuple[str, ...] = tuple(item.value for item in OperationType)


class OperationStatus(StrEnum):
    """Operation lifecycle states (PRD section 11)."""

    QUEUED = "queued"
    AWAITING_AUTHORIZED_PROVIDER = "awaiting_authorized_provider"
    PROCESSING = "processing"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"
    UNSUPPORTED = "unsupported"


OPERATION_STATUSES: tuple[str, ...] = tuple(item.value for item in OperationStatus)

# An operation is "active" while it occupies a queue slot. Only one active
# operation per account is allowed (PRD section 10, rules 3 and 5).
ACTIVE_OPERATION_STATUSES: tuple[str, ...] = (
    OperationStatus.QUEUED.value,
    OperationStatus.AWAITING_AUTHORIZED_PROVIDER.value,
    OperationStatus.PROCESSING.value,
)

TERMINAL_OPERATION_STATUSES: tuple[str, ...] = (
    OperationStatus.SUCCEEDED.value,
    OperationStatus.FAILED.value,
    OperationStatus.CANCELLED.value,
    OperationStatus.UNSUPPORTED.value,
)


class AuthorizationStatus(StrEnum):
    AUTHORIZED = "authorized"
    PENDING = "pending"
    UNVERIFIED = "unverified"
    NOT_AUTHORIZED = "not_authorized"


AUTHORIZATION_STATUSES: tuple[str, ...] = tuple(item.value for item in AuthorizationStatus)


class CapabilityName(StrEnum):
    DISCOVER_ACCOUNTS = "discover_accounts"
    READ_ACCOUNT = "read_account"
    FOLLOW = "follow"
    UNFOLLOW = "unfollow"


CAPABILITY_NAMES: tuple[str, ...] = tuple(item.value for item in CapabilityName)


class SettingKey(StrEnum):
    LANGUAGE = "language"
    SEARCH_COUNTRY = "search.country"
    SEARCH_TARGET_ACCOUNT_TYPE = "search.target_account_type"
    SEARCH_FIELD = "search.field"
    SEARCH_LANGUAGES = "search.languages"
    SEARCH_DEDUPLICATE = "search.deduplicate"
    SCHEMA_VERSION = "schema.version"
    SEED_KEYWORDS_DONE = "seed.keywords_done"
    DISCOVERY_FILE_PATH = "discovery.file_path"
    DISCOVERY_LAST_RUN = "discovery.last_run"
    FOLLOW_QUEUE_PAUSED = "operations.follow_queue_paused"
    UNFOLLOW_QUEUE_PAUSED = "operations.unfollow_queue_paused"
    OFFICIAL_CLIENT_KEY = "official.client_key"
    OFFICIAL_REDIRECT_URI = "official.redirect_uri"
    OFFICIAL_SCOPES = "official.scopes"


SCHEMA_VERSION = "1"
DEFAULT_OFFICIAL_REDIRECT_URI = "http://localhost:8765/callback"
DEFAULT_OFFICIAL_SCOPES = "user.info.basic"

DEFAULT_SETTINGS: dict[str, str] = {
    SettingKey.LANGUAGE.value: Language.ARABIC.value,
    SettingKey.SEARCH_COUNTRY.value: "all",
    SettingKey.SEARCH_TARGET_ACCOUNT_TYPE.value: "personal",
    SettingKey.SEARCH_FIELD.value: "all",
    SettingKey.SEARCH_LANGUAGES.value: "ar,en",
    SettingKey.SEARCH_DEDUPLICATE.value: "true",
    SettingKey.SCHEMA_VERSION.value: SCHEMA_VERSION,
    SettingKey.DISCOVERY_FILE_PATH.value: "",
    SettingKey.FOLLOW_QUEUE_PAUSED.value: "false",
    SettingKey.UNFOLLOW_QUEUE_PAUSED.value: "false",
    SettingKey.OFFICIAL_CLIENT_KEY.value: "",
    SettingKey.OFFICIAL_REDIRECT_URI.value: DEFAULT_OFFICIAL_REDIRECT_URI,
    SettingKey.OFFICIAL_SCOPES.value: DEFAULT_OFFICIAL_SCOPES,
}


class SearchRunStatus(StrEnum):
    COMPLETED = "completed"
    CANCELLED = "cancelled"
    FAILED = "failed"


class AdapterSkipReason(StrEnum):
    UNSUPPORTED = "unsupported"
    UNAUTHORIZED = "unauthorized"
    DISABLED = "disabled"

# Approved follow-back search keywords (PRD section 5).
APPROVED_KEYWORDS: tuple[tuple[str, str], ...] = (
    ("فولو باك", KeywordLanguage.ARABIC.value),
    ("رد المتابعة", KeywordLanguage.ARABIC.value),
    ("تابعني أتابعك", KeywordLanguage.ARABIC.value),
    ("متابعة مقابل متابعة", KeywordLanguage.ARABIC.value),
    ("تبادل المتابعة", KeywordLanguage.ARABIC.value),
    ("متابعين مقابل متابعة", KeywordLanguage.ARABIC.value),
    ("تابع وأتابعك", KeywordLanguage.ARABIC.value),
    ("متابعة متبادلة", KeywordLanguage.ARABIC.value),
    ("Follow Back", KeywordLanguage.ENGLISH.value),
    ("Follow for Follow", KeywordLanguage.ENGLISH.value),
    ("F4F", KeywordLanguage.ENGLISH.value),
    ("Follow Me", KeywordLanguage.ENGLISH.value),
    ("I Follow Back", KeywordLanguage.ENGLISH.value),
    ("Mutual Follow", KeywordLanguage.ENGLISH.value),
    ("Follow Exchange", KeywordLanguage.ENGLISH.value),
)

# Fixed option codes used by the settings cards.
OPTION_ALL = "all"
