"""Persistent application settings (``app_settings`` table)."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select

from app.constants import (
    OPTION_ALL,
    SUPPORTED_LANGUAGES,
    TARGET_ACCOUNT_TYPE_OPTIONS,
    Language,
    SettingKey,
)
from app.database.database import Database
from app.database.models import AppSetting, utcnow


@dataclass(frozen=True)
class SearchDefaults:
    """Search configuration shared by the Discover page and, later, the engine."""

    country: str = OPTION_ALL
    target_account_type: str = "personal"
    field: str = OPTION_ALL
    languages: tuple[str, ...] = ("ar", "en")
    deduplicate: bool = True


class SettingsService:
    def __init__(self, db: Database) -> None:
        self._db = db

    # -- generic key/value -------------------------------------------------
    def get(self, key: str, default: str | None = None) -> str | None:
        with self._db.session() as session:
            row = session.scalar(select(AppSetting).where(AppSetting.setting_key == key))
            if row is None or row.setting_value is None:
                return default
            return row.setting_value

    def set(self, key: str, value: str) -> None:
        self._set_many({key: value})

    def _set_many(self, values: dict[str, str]) -> None:
        with self._db.session() as session:
            for key, value in values.items():
                row = session.scalar(select(AppSetting).where(AppSetting.setting_key == key))
                if row is None:
                    session.add(AppSetting(setting_key=key, setting_value=str(value)))
                else:
                    row.setting_value = str(value)
                    row.updated_at = utcnow()

    # -- language ------------------------------------------------------------
    def get_language(self) -> str:
        language = self.get(SettingKey.LANGUAGE.value, Language.ARABIC.value)
        if language not in SUPPORTED_LANGUAGES:
            return Language.ARABIC.value
        return language  # type: ignore[return-value]

    def set_language(self, language: str) -> None:
        if language not in SUPPORTED_LANGUAGES:
            raise ValueError(f"Unsupported language: {language!r}")
        self.set(SettingKey.LANGUAGE.value, language)

    # -- search defaults ------------------------------------------------------
    def get_search_defaults(self) -> SearchDefaults:
        country = self.get(SettingKey.SEARCH_COUNTRY.value, OPTION_ALL) or OPTION_ALL
        target = self.get(SettingKey.SEARCH_TARGET_ACCOUNT_TYPE.value, "personal") or "personal"
        if target not in TARGET_ACCOUNT_TYPE_OPTIONS:
            target = "personal"
        field = self.get(SettingKey.SEARCH_FIELD.value, OPTION_ALL) or OPTION_ALL

        raw_languages = self.get(SettingKey.SEARCH_LANGUAGES.value, "ar,en") or "ar,en"
        languages = tuple(
            dict.fromkeys(
                part.strip()
                for part in raw_languages.split(",")
                if part.strip() in SUPPORTED_LANGUAGES
            )
        ) or ("ar", "en")

        dedupe_raw = (self.get(SettingKey.SEARCH_DEDUPLICATE.value, "true") or "true").strip().lower()
        deduplicate = dedupe_raw in {"1", "true", "yes", "on"}

        return SearchDefaults(
            country=country,
            target_account_type=target,
            field=field,
            languages=languages,
            deduplicate=deduplicate,
        )

    def set_target_account_type(self, value: str) -> None:
        if value not in TARGET_ACCOUNT_TYPE_OPTIONS:
            raise ValueError(f"Unsupported target account type: {value!r}")
        self.set(SettingKey.SEARCH_TARGET_ACCOUNT_TYPE.value, value)

    def set_search_deduplicate(self, enabled: bool) -> None:
        self.set(SettingKey.SEARCH_DEDUPLICATE.value, "true" if enabled else "false")
