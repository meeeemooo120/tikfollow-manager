"""Idempotent initial data for a fresh database.

Seeding only inserts missing defaults. User changes (language, edited or
deleted keywords, search settings) are never overwritten on later startups.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.constants import APPROVED_KEYWORDS, DEFAULT_SETTINGS, SettingKey
from app.database.models import AppSetting, DataSource, ProviderCapability, SearchKeyword
from app.providers import get_builtin_providers


def seed_defaults(session: Session) -> None:
    """Populate settings, approved keywords and provider capabilities."""
    _seed_settings(session)
    _seed_keywords(session)
    _sync_providers(session)
    session.flush()


def _get_setting(session: Session, key: str) -> AppSetting | None:
    return session.scalar(select(AppSetting).where(AppSetting.setting_key == key))


def _seed_settings(session: Session) -> None:
    for key, value in DEFAULT_SETTINGS.items():
        if _get_setting(session, key) is None:
            session.add(AppSetting(setting_key=key, setting_value=value))


def _seed_keywords(session: Session) -> None:
    flag_key = SettingKey.SEED_KEYWORDS_DONE.value
    flag = _get_setting(session, flag_key)
    if flag is not None and flag.setting_value == "true":
        return

    existing = {keyword.lower() for keyword in session.scalars(select(SearchKeyword.keyword))}
    for keyword, language in APPROVED_KEYWORDS:
        if keyword.lower() not in existing:
            session.add(SearchKeyword(keyword=keyword, language=language, enabled=True))
            existing.add(keyword.lower())

    if flag is None:
        session.add(AppSetting(setting_key=flag_key, setting_value="true"))
    else:
        flag.setting_value = "true"


def _sync_providers(session: Session) -> None:
    for provider in get_builtin_providers():
        source = session.scalar(select(DataSource).where(DataSource.source_name == provider.provider_name))
        if source is None:
            source = DataSource(source_name=provider.provider_name, source_type=provider.source_type)
            session.add(source)
        source.source_type = provider.source_type
        source.enabled = provider.is_enabled()
        source.authorization_status = provider.authorization_status

        for capability in provider.capabilities():
            row = session.scalar(
                select(ProviderCapability).where(
                    ProviderCapability.provider_name == provider.provider_name,
                    ProviderCapability.capability_name == capability.capability_name,
                )
            )
            if row is None:
                row = ProviderCapability(
                    provider_name=provider.provider_name,
                    capability_name=capability.capability_name,
                )
                session.add(row)
            row.is_supported = capability.is_supported
            row.authorization_status = capability.authorization_status
            row.verified_at = capability.verified_at
            row.notes = capability.notes
