"""Read queries over discovered accounts (used by the Discover page)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from math import ceil

from sqlalchemy import func, select

from app.constants import RELEVANCE_CLASSES
from app.database.database import Database
from app.database.models import DataSource, DiscoveredAccount


@dataclass(frozen=True)
class DiscoveredAccountRow:
    id: int
    username: str
    display_name: str | None
    profile_url: str | None
    account_type: str | None
    country: str | None
    followers_count: int | None
    following_count: int | None
    relevance_score: float | None
    classification: str | None
    discovery_keyword: str | None
    source_name: str | None
    source_type: str | None
    first_seen_at: datetime
    last_seen_at: datetime


@dataclass(frozen=True)
class DiscoveredPage:
    """One page of results plus pagination metadata."""

    items: tuple[DiscoveredAccountRow, ...]
    total: int
    limit: int
    offset: int

    @property
    def page_count(self) -> int:
        if self.limit <= 0:
            return 1
        return max(1, ceil(self.total / self.limit))

    @property
    def page_index(self) -> int:
        return self.offset // self.limit if self.limit > 0 else 0

    @property
    def has_previous(self) -> bool:
        return self.offset > 0

    @property
    def has_next(self) -> bool:
        return self.offset + len(self.items) < self.total

    @property
    def showing_from(self) -> int:
        return self.offset + 1 if self.items else 0

    @property
    def showing_to(self) -> int:
        return self.offset + len(self.items)


class AccountService:
    def __init__(self, db: Database) -> None:
        self._db = db

    def list_discovered(
        self,
        *,
        classification: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> DiscoveredPage:
        """Return discovered accounts ordered by relevance (highest first)."""
        if classification is not None and classification not in RELEVANCE_CLASSES:
            raise ValueError(f"Unsupported classification: {classification!r}")
        limit = max(1, min(int(limit), 500))
        offset = max(0, int(offset))

        with self._db.session() as session:
            count_statement = select(func.count()).select_from(DiscoveredAccount)
            if classification is not None:
                count_statement = count_statement.where(
                    DiscoveredAccount.classification == classification
                )
            total = int(session.scalar(count_statement) or 0)

            statement = (
                select(DiscoveredAccount, DataSource.source_name, DataSource.source_type)
                .outerjoin(DataSource, DiscoveredAccount.source_id == DataSource.id)
                .order_by(
                    DiscoveredAccount.relevance_score.is_(None),
                    DiscoveredAccount.relevance_score.desc(),
                    DiscoveredAccount.last_seen_at.desc(),
                    DiscoveredAccount.id.desc(),
                )
                .limit(limit)
                .offset(offset)
            )
            if classification is not None:
                statement = statement.where(DiscoveredAccount.classification == classification)

            rows = session.execute(statement).all()
            items = tuple(
                DiscoveredAccountRow(
                    id=account.id,
                    username=account.username,
                    display_name=account.display_name,
                    profile_url=account.profile_url,
                    account_type=account.account_type,
                    country=account.country,
                    followers_count=account.followers_count,
                    following_count=account.following_count,
                    relevance_score=account.relevance_score,
                    classification=account.classification,
                    discovery_keyword=account.discovery_keyword,
                    source_name=source_name,
                    source_type=source_type,
                    first_seen_at=account.first_seen_at,
                    last_seen_at=account.last_seen_at,
                )
                for account, source_name, source_type in rows
            )
        return DiscoveredPage(items=items, total=total, limit=limit, offset=offset)
