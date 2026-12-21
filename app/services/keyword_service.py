"""Search keyword management (``search_keywords`` table)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.constants import KEYWORD_LANGUAGES, KeywordLanguage
from app.database.database import Database
from app.database.models import SearchKeyword, utcnow

MAX_KEYWORD_LENGTH = 120
_ARABIC_RE = re.compile(r"[\u0600-\u06FF]")
_WHITESPACE_RE = re.compile(r"\s+")


class KeywordError(ValueError):
    """Base class for keyword validation / persistence errors."""


class InvalidKeywordError(KeywordError):
    pass


class DuplicateKeywordError(KeywordError):
    pass


class KeywordNotFoundError(KeywordError):
    pass


def normalize_keyword(raw: str) -> str:
    """Trim and collapse internal whitespace."""
    return _WHITESPACE_RE.sub(" ", (raw or "").strip())


def detect_language(keyword: str) -> str:
    """Detect Arabic vs English from the keyword text itself."""
    return KeywordLanguage.ARABIC.value if _ARABIC_RE.search(keyword) else KeywordLanguage.ENGLISH.value


@dataclass(frozen=True)
class KeywordDTO:
    id: int
    keyword: str
    language: str
    enabled: bool
    created_at: datetime
    updated_at: datetime


def _to_dto(row: SearchKeyword) -> KeywordDTO:
    return KeywordDTO(
        id=row.id,
        keyword=row.keyword,
        language=row.language,
        enabled=row.enabled,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


class KeywordService:
    def __init__(self, db: Database) -> None:
        self._db = db

    def list_keywords(self, enabled_only: bool = False) -> list[KeywordDTO]:
        with self._db.session() as session:
            statement = select(SearchKeyword).order_by(SearchKeyword.id)
            if enabled_only:
                statement = statement.where(SearchKeyword.enabled.is_(True))
            return [_to_dto(row) for row in session.scalars(statement)]

    def get(self, keyword_id: int) -> KeywordDTO | None:
        with self._db.session() as session:
            row = session.get(SearchKeyword, keyword_id)
            return _to_dto(row) if row is not None else None

    def add_keyword(self, keyword: str, language: str | None = None) -> KeywordDTO:
        normalized = normalize_keyword(keyword)
        if not normalized or len(normalized) > MAX_KEYWORD_LENGTH:
            raise InvalidKeywordError("Keyword must contain 1-120 characters.")
        language = language or detect_language(normalized)
        if language not in KEYWORD_LANGUAGES:
            raise InvalidKeywordError(f"Unsupported keyword language: {language!r}")

        try:
            with self._db.session() as session:
                existing = session.scalar(
                    select(SearchKeyword).where(func.lower(SearchKeyword.keyword) == normalized.lower())
                )
                if existing is not None:
                    raise DuplicateKeywordError(normalized)
                row = SearchKeyword(keyword=normalized, language=language, enabled=True)
                session.add(row)
                session.flush()
                return _to_dto(row)
        except IntegrityError as exc:  # concurrent insert of the same keyword
            raise DuplicateKeywordError(normalized) from exc

    def update_keyword(
        self,
        keyword_id: int,
        *,
        keyword: str | None = None,
        language: str | None = None,
        enabled: bool | None = None,
    ) -> KeywordDTO:
        if language is not None and language not in KEYWORD_LANGUAGES:
            raise InvalidKeywordError(f"Unsupported keyword language: {language!r}")

        with self._db.session() as session:
            row = session.get(SearchKeyword, keyword_id)
            if row is None:
                raise KeywordNotFoundError(keyword_id)
            if keyword is not None:
                normalized = normalize_keyword(keyword)
                if not normalized or len(normalized) > MAX_KEYWORD_LENGTH:
                    raise InvalidKeywordError("Keyword must contain 1-120 characters.")
                duplicate = session.scalar(
                    select(SearchKeyword).where(
                        func.lower(SearchKeyword.keyword) == normalized.lower(),
                        SearchKeyword.id != keyword_id,
                    )
                )
                if duplicate is not None:
                    raise DuplicateKeywordError(normalized)
                row.keyword = normalized
            if language is not None:
                row.language = language
            if enabled is not None:
                row.enabled = bool(enabled)
            row.updated_at = utcnow()
            session.flush()
            return _to_dto(row)

    def set_enabled(self, keyword_id: int, enabled: bool) -> KeywordDTO:
        return self.update_keyword(keyword_id, enabled=enabled)

    def delete_keyword(self, keyword_id: int) -> None:
        with self._db.session() as session:
            row = session.get(SearchKeyword, keyword_id)
            if row is None:
                raise KeywordNotFoundError(keyword_id)
            session.delete(row)
