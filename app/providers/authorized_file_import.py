"""Authorized local-file data source adapter.

This adapter reads account records from a CSV / JSON / JSONL file that the
user explicitly selects and is permitted to use (for example an export from a
provider they are authorized to use, or a public dataset whose terms allow
it). It performs **no network access**, no browser automation and makes no
claim about TikTok's own data.

Supported formats
-----------------
* CSV (UTF-8 / UTF-8 BOM, comma / semicolon / tab / pipe delimited)
* JSON: a list of objects, or an object containing ``accounts`` / ``items`` /
  ``data`` / ``results`` as a list of objects
* JSONL: one JSON object per line

Field aliases (case-insensitive, spaces/dashes become underscores)
-------------------------------------------------------------------
``username`` (required, aliases: user_name, user, handle)
``display_name`` (nickname, full_name, name)
``bio`` (signature, description, about)
``country`` (country_code, region) — ISO-like code, 2–8 ASCII letters
``account_type`` (type, account_category) — personal / business hints
``is_business`` (business_account) — true marks a business account
``followers_count`` (followers, follower_count)
``following_count`` (following)
``profile_image_url`` (avatar, avatar_url, profile_image)
``observed_at`` (observed, timestamp) — ISO datetime or epoch seconds
``keyword`` (discovery_keyword, search_keyword) — explicit keyword column
``tags`` (hashtags, keywords_text) — extra text searched for the keyword

Keyword matching
----------------
A row matches the requested keyword when its explicit ``keyword`` column
equals the keyword, or when the normalised keyword appears in the row's
``display_name`` / ``bio`` / ``tags`` text.
"""

from __future__ import annotations

import csv
import io
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.constants import AuthorizationStatus, CapabilityName
from app.core.text_utils import normalize_search_text
from app.providers.base_provider import (
    BaseProvider,
    CapabilityNotSupportedError,
    ProviderCapabilitySpec,
    ProviderSearchError,
    RawAccountRecord,
    SearchRequest,
)

#: The adapter contract was reviewed and accepted on this date (local files only).
VERIFIED_AT = datetime(2026, 12, 21)

SUPPORTED_SUFFIXES = frozenset({".csv", ".json", ".jsonl"})

_FIELD_ALIASES: dict[str, tuple[str, ...]] = {
    "username": ("username", "user_name", "user", "handle"),
    "display_name": ("display_name", "nickname", "full_name", "name"),
    "bio": ("bio", "signature", "description", "about"),
    "country": ("country", "country_code", "region"),
    "account_type": ("account_type", "type", "account_category"),
    "is_business": ("is_business", "business_account"),
    "followers_count": ("followers_count", "followers", "follower_count"),
    "following_count": ("following_count", "following"),
    "profile_image_url": ("profile_image_url", "avatar", "avatar_url", "profile_image"),
    "observed_at": ("observed_at", "observed", "timestamp"),
    "keyword": ("keyword", "discovery_keyword", "search_keyword"),
    "tags": ("tags", "hashtags", "keywords_text"),
}

_INT_RE = re.compile(r"^(\d+(?:\.\d+)?)\s*([kmb])?$", re.IGNORECASE)
_KEY_RE = re.compile(r"[\s\-]+")
_ACCOUNT_TYPE_MAP: dict[str, str] = {
    "personal": "personal",
    "creator": "personal",
    "individual": "personal",
    "business": "business",
    "company": "business",
    "brand": "business",
}
_TRUE_STRINGS = frozenset({"true", "1", "yes", "y", "نعم"})
_FALSE_STRINGS = frozenset({"false", "0", "no", "n", "لا"})
_COUNTRY_RE = re.compile(r"^[A-Za-z]{2,8}$")
_MAX_INT_VALUE = 10**15


def _normalize_key(key: Any) -> str:
    return _KEY_RE.sub("_", str(key).strip().lower())


def _normalize_row(row: dict[str, Any]) -> dict[str, Any]:
    return {_normalize_key(key): value for key, value in row.items() if isinstance(key, str)}


def _lookup(row: dict[str, Any], field: str) -> Any:
    for alias in _FIELD_ALIASES[field]:
        if alias in row:
            value = row[alias]
            if value is None:
                continue
            if isinstance(value, str) and not value.strip():
                continue
            return value
    return None


def _has_any_key(row: dict[str, Any], field: str) -> bool:
    return any(alias in row for alias in _FIELD_ALIASES[field])


def _as_text(value: Any) -> str | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (list, tuple)):
        parts = [str(item).strip() for item in value if item is not None and not isinstance(item, bool)]
        value = " ".join(part for part in parts if part)
    text = str(value).strip()
    return text or None


def _parse_account_type(value: str | None) -> str | None:
    if value is None:
        return None
    return _ACCOUNT_TYPE_MAP.get(value.strip().lower())


def _parse_bool(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in _TRUE_STRINGS:
            return True
        if lowered in _FALSE_STRINGS:
            return False
    return None


def _parse_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if 0 <= value <= _MAX_INT_VALUE else None
    if isinstance(value, float):
        if value.is_integer() and 0 <= value <= _MAX_INT_VALUE:
            return int(value)
        return None
    if isinstance(value, str):
        cleaned = value.strip().replace(",", "").replace("_", "").replace(" ", "")
        match = _INT_RE.match(cleaned)
        if not match:
            return None
        number = float(match.group(1))
        suffix = (match.group(2) or "").lower()
        multiplier = {"": 1, "k": 1_000, "m": 1_000_000, "b": 1_000_000_000}[suffix]
        result = int(round(number * multiplier))
        return result if 0 <= result <= _MAX_INT_VALUE else None
    return None


def _parse_datetime(value: Any) -> datetime | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, datetime):
        return _to_naive_utc(value)
    if isinstance(value, (int, float)):
        try:
            return datetime.fromtimestamp(float(value), tz=timezone.utc).replace(tzinfo=None)
        except (OverflowError, OSError, ValueError):
            return None
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        if re.fullmatch(r"\d{9,11}(?:\.\d+)?", text):
            try:
                return datetime.fromtimestamp(float(text), tz=timezone.utc).replace(tzinfo=None)
            except (OverflowError, OSError, ValueError):
                return None
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return None
        return _to_naive_utc(parsed)
    return None


def _to_naive_utc(value: datetime) -> datetime:
    if value.tzinfo is not None:
        return value.astimezone(timezone.utc).replace(tzinfo=None)
    return value


class AuthorizedFileImportAdapter(BaseProvider):
    """Discovery adapter over a local data file chosen by the user."""

    provider_name = "authorized_file_import"
    source_type = "local_file"
    authorization_status = AuthorizationStatus.AUTHORIZED.value

    _CAPABILITIES: tuple[ProviderCapabilitySpec, ...] = (
        ProviderCapabilitySpec(
            capability_name=CapabilityName.DISCOVER_ACCOUNTS.value,
            is_supported=True,
            authorization_status=AuthorizationStatus.AUTHORIZED.value,
            verified_at=VERIFIED_AT,
            notes=(
                "مصدر محلي بالكامل: يقرأ فقط ملفات البيانات التي يختارها المستخدم ويقر باستخدامها؛ "
                "لا يتصل بـ TikTok ولا ينفذ أي عملية متابعة."
            ),
        ),
        ProviderCapabilitySpec(
            capability_name=CapabilityName.READ_ACCOUNT.value,
            is_supported=False,
            authorization_status=AuthorizationStatus.NOT_AUTHORIZED.value,
            notes="لا يتصل المصدر المحلي بالمنصة لقراءة حسابات إضافية.",
        ),
        ProviderCapabilitySpec(
            capability_name=CapabilityName.FOLLOW.value,
            is_supported=False,
            authorization_status=AuthorizationStatus.NOT_AUTHORIZED.value,
            notes="المصدر المحلي لا ينفذ عمليات متابعة.",
        ),
        ProviderCapabilitySpec(
            capability_name=CapabilityName.UNFOLLOW.value,
            is_supported=False,
            authorization_status=AuthorizationStatus.NOT_AUTHORIZED.value,
            notes="المصدر المحلي لا ينفذ عمليات إلغاء متابعة.",
        ),
    )

    def __init__(self, file_path: str | Path | None = None) -> None:
        self._file_path: Path | None = Path(file_path).expanduser() if file_path else None
        self._rows: list[dict[str, Any]] | None = None
        self._cached_signature: tuple[float, int] | None = None

    @property
    def file_path(self) -> Path | None:
        return self._file_path

    def set_file_path(self, file_path: str | Path | None) -> None:
        self._file_path = Path(file_path).expanduser() if file_path else None
        self._rows = None
        self._cached_signature = None

    def is_enabled(self) -> bool:
        # The adapter is registered and available; a missing file is reported
        # as a configuration error when a search actually runs.
        return True

    def capabilities(self) -> tuple[ProviderCapabilitySpec, ...]:
        return self._CAPABILITIES

    # ------------------------------------------------------------- searching
    def search(self, request: SearchRequest) -> list[RawAccountRecord]:
        if not self.supports(CapabilityName.DISCOVER_ACCOUNTS.value):
            raise CapabilityNotSupportedError("authorized_file_import cannot discover accounts")
        needle = normalize_search_text(request.keyword)
        if not needle:
            raise ProviderSearchError("empty_keyword", "كلمة البحث فارغة.")
        rows = self._load_rows()
        return [self._to_record(row) for row in rows if self._row_matches(row, needle)]

    def _row_matches(self, row: dict[str, Any], needle: str) -> bool:
        explicit_keyword = _as_text(_lookup(row, "keyword"))
        if explicit_keyword is not None and normalize_search_text(explicit_keyword) == needle:
            return True
        parts = [
            _as_text(_lookup(row, "display_name")),
            _as_text(_lookup(row, "bio")),
            _as_text(_lookup(row, "tags")),
        ]
        haystack = normalize_search_text(" ".join(part for part in parts if part))
        return bool(haystack) and needle in haystack

    def _to_record(self, row: dict[str, Any]) -> RawAccountRecord:
        account_type = _parse_account_type(_as_text(_lookup(row, "account_type")))
        if account_type is None and _parse_bool(_lookup(row, "is_business")) is True:
            account_type = "business"
        return RawAccountRecord(
            username=_as_text(_lookup(row, "username")) or "",
            display_name=_as_text(_lookup(row, "display_name")),
            bio=_as_text(_lookup(row, "bio")),
            country=_as_text(_lookup(row, "country")),
            account_type=account_type,
            followers_count=_parse_int(_lookup(row, "followers_count")),
            following_count=_parse_int(_lookup(row, "following_count")),
            profile_image_url=_as_text(_lookup(row, "profile_image_url")),
            observed_at=_parse_datetime(_lookup(row, "observed_at")),
        )

    # --------------------------------------------------------------- loading
    def _load_rows(self) -> list[dict[str, Any]]:
        if self._file_path is None:
            raise ProviderSearchError("file_not_selected", "لم يتم اختيار ملف بيانات محلي.")
        path = self._file_path
        try:
            if not path.exists():
                raise ProviderSearchError("file_not_found", f"الملف غير موجود: {path}")
            if not path.is_file():
                raise ProviderSearchError("file_not_found", f"المسار ليس ملفاً: {path}")
            stat = path.stat()
        except OSError as exc:
            raise ProviderSearchError("read_error", f"تعذر الوصول إلى الملف: {exc}") from exc

        suffix = path.suffix.lower()
        if suffix not in SUPPORTED_SUFFIXES:
            raise ProviderSearchError(
                "unsupported_format", f"صيغة الملف غير مدعومة: {suffix or 'بدون امتداد'}"
            )

        signature = (stat.st_mtime, stat.st_size)
        if self._rows is not None and self._cached_signature == signature:
            return self._rows

        try:
            rows = self._read_file(path, suffix)
        except ProviderSearchError:
            raise
        except (OSError, UnicodeDecodeError, csv.Error) as exc:
            raise ProviderSearchError("read_error", f"تعذر قراءة الملف: {exc}") from exc

        if rows and not any(_has_any_key(row, "username") for row in rows):
            raise ProviderSearchError("missing_username_column", "الملف لا يحتوي على حقل username.")

        self._rows = rows
        self._cached_signature = signature
        return rows

    def _read_file(self, path: Path, suffix: str) -> list[dict[str, Any]]:
        text = path.read_text(encoding="utf-8-sig")
        if suffix == ".csv":
            return self._read_csv(text)
        if suffix == ".json":
            return self._read_json(text)
        return self._read_jsonl(text)

    @staticmethod
    def _read_csv(text: str) -> list[dict[str, Any]]:
        if not text.strip():
            return []
        delimiter = ","
        try:
            delimiter = csv.Sniffer().sniff(text[:4096], delimiters=",;\t|").delimiter
        except csv.Error:
            first_line = text.splitlines()[0]
            if "," not in first_line and ";" in first_line:
                delimiter = ";"
            elif "," not in first_line and "\t" in first_line:
                delimiter = "\t"
        reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)
        if not reader.fieldnames:
            return []
        normalized_fields = {_normalize_key(name) for name in reader.fieldnames if name is not None}
        if not any(alias in normalized_fields for alias in _FIELD_ALIASES["username"]):
            raise ProviderSearchError("missing_username_column", "الملف لا يحتوي على عمود username.")
        rows: list[dict[str, Any]] = []
        for raw_row in reader:
            row = {
                key: value
                for key, value in raw_row.items()
                if isinstance(key, str) and key.strip()
            }
            if not any(
                isinstance(value, str) and value.strip() for value in row.values()
            ):
                continue  # skip completely empty lines
            rows.append(_normalize_row(row))
        return rows

    @staticmethod
    def _read_json(text: str) -> list[dict[str, Any]]:
        if not text.strip():
            return []
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ProviderSearchError("invalid_json", f"ملف JSON غير صالح: {exc}") from exc
        items: Any = data
        if isinstance(data, dict):
            for key in ("accounts", "items", "data", "results"):
                if isinstance(data.get(key), list):
                    items = data[key]
                    break
            else:
                raise ProviderSearchError(
                    "invalid_rows", "ملف JSON يجب أن يكون قائمة حسابات أو يحتوي accounts/items/data/results."
                )
        if not isinstance(items, list):
            raise ProviderSearchError("invalid_rows", "ملف JSON يجب أن يحتوي قائمة كائنات.")
        rows: list[dict[str, Any]] = []
        for index, item in enumerate(items, start=1):
            if not isinstance(item, dict):
                raise ProviderSearchError("invalid_rows", f"العنصر رقم {index} في JSON ليس كائناً.")
            rows.append(_normalize_row(item))
        return rows

    @staticmethod
    def _read_jsonl(text: str) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for line_number, line in enumerate(text.splitlines(), start=1):
            if not line.strip():
                continue
            try:
                item = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ProviderSearchError(
                    "invalid_json", f"سطر JSON غير صالح رقم {line_number}: {exc}"
                ) from exc
            if not isinstance(item, dict):
                raise ProviderSearchError(
                    "invalid_rows", f"السطر رقم {line_number} ليس كائن JSON."
                )
            rows.append(_normalize_row(item))
        return rows


__all__ = ["AuthorizedFileImportAdapter", "SUPPORTED_SUFFIXES", "VERIFIED_AT"]
