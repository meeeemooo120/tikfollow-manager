"""Aggregated statistics for the Dashboard (computed from real DB rows)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, select

from app.constants import (
    OPERATION_STATUSES,
    OperationStatus,
    OperationType,
    RelevanceClass,
)
from app.database.database import Database
from app.database.models import DiscoveredAccount, OperationLog, OperationQueue, SearchKeyword
from app.services.operation_query_service import REMOVED_EVENT


@dataclass(frozen=True)
class DashboardStats:
    total_accounts: int = 0
    follow_back_accounts: int = 0
    high_relevance_accounts: int = 0
    follow_queue_count: int = 0
    unfollow_queue_count: int = 0
    succeeded_operations: int = 0
    failed_operations: int = 0
    unsupported_operations: int = 0
    last_discovery_at: datetime | None = None
    total_keywords: int = 0
    active_keywords: int = 0


class DashboardService:
    def __init__(self, db: Database) -> None:
        self._db = db

    def get_stats(self) -> DashboardStats:
        with self._db.session() as session:
            def count(statement) -> int:
                return int(session.scalar(statement) or 0)

            total_accounts = count(select(func.count()).select_from(DiscoveredAccount))

            # Accounts discovered through a follow-back keyword carry a discovery_keyword.
            follow_back_accounts = count(
                select(func.count())
                .select_from(DiscoveredAccount)
                .where(
                    DiscoveredAccount.discovery_keyword.is_not(None),
                    func.trim(DiscoveredAccount.discovery_keyword) != "",
                )
            )

            high_relevance_accounts = count(
                select(func.count())
                .select_from(DiscoveredAccount)
                .where(DiscoveredAccount.classification == RelevanceClass.HIGH.value)
            )

            # Queue counts reflect the accounts currently prepared in each queue
            # (every non-removed entry regardless of its status), matching what
            # the Auto Follow / Auto Unfollow pages display.
            removed_ids = set(
                session.scalars(
                    select(OperationLog.operation_id).where(OperationLog.event_type == REMOVED_EVENT)
                ).all()
            )

            def queue_count(operation_type: OperationType) -> int:
                statement = (
                    select(func.count())
                    .select_from(OperationQueue)
                    .where(OperationQueue.operation_type == operation_type.value)
                )
                if removed_ids:
                    statement = statement.where(OperationQueue.id.not_in(removed_ids))
                return count(statement)

            def status_count(status: OperationStatus) -> int:
                return count(
                    select(func.count())
                    .select_from(OperationQueue)
                    .where(OperationQueue.status == status.value)
                )

            last_discovery_at = session.scalar(select(func.max(DiscoveredAccount.last_seen_at)))

            total_keywords = count(select(func.count()).select_from(SearchKeyword))
            active_keywords = count(
                select(func.count()).select_from(SearchKeyword).where(SearchKeyword.enabled.is_(True))
            )

            # Sanity guard: any future status must be reflected here explicitly.
            assert len(OPERATION_STATUSES) == len(OperationStatus)

            return DashboardStats(
                total_accounts=total_accounts,
                follow_back_accounts=follow_back_accounts,
                high_relevance_accounts=high_relevance_accounts,
                follow_queue_count=queue_count(OperationType.FOLLOW),
                unfollow_queue_count=queue_count(OperationType.UNFOLLOW),
                succeeded_operations=status_count(OperationStatus.SUCCEEDED),
                failed_operations=status_count(OperationStatus.FAILED),
                unsupported_operations=status_count(OperationStatus.UNSUPPORTED),
                last_discovery_at=last_discovery_at,
                total_keywords=total_keywords,
                active_keywords=active_keywords,
            )
