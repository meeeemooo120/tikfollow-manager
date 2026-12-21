"""Read-only queries over stored operations and their transition logs."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select

from app.constants import OPERATION_TYPES
from app.database.database import Database
from app.database.models import DiscoveredAccount, OperationLog, OperationQueue

REMOVED_EVENT = "removed_from_queue"


@dataclass(frozen=True)
class OperationRowDTO:
    id: int
    account_id: int
    username: str
    profile_url: str | None
    relevance_score: float | None
    operation_type: str
    status: str
    reason: str | None
    source_provider: str | None
    created_at: datetime
    started_at: datetime | None
    completed_at: datetime | None
    result_message: str | None
    error_message: str | None
    queue_removed: bool = False


@dataclass(frozen=True)
class OperationLogDTO:
    id: int
    operation_id: int
    event_type: str
    previous_status: str | None
    new_status: str | None
    details: str | None
    created_at: datetime


class OperationQueryService:
    def __init__(self, db: Database) -> None:
        self._db = db

    def list_operations(
        self,
        operation_type: str | None = None,
        *,
        exclude_removed: bool = False,
    ) -> list[OperationRowDTO]:
        """List operations newest first.

        ``exclude_removed`` hides entries that the user removed from their
        queue view (they remain in the operation history, which is the default).
        """
        if operation_type is not None and operation_type not in OPERATION_TYPES:
            raise ValueError(f"Unsupported operation type: {operation_type!r}")

        statement = (
            select(OperationQueue, DiscoveredAccount)
            .join(DiscoveredAccount, OperationQueue.account_id == DiscoveredAccount.id)
            .order_by(OperationQueue.created_at.desc(), OperationQueue.id.desc())
        )
        if operation_type is not None:
            statement = statement.where(OperationQueue.operation_type == operation_type)

        with self._db.session() as session:
            removed_ids = set(
                session.scalars(
                    select(OperationLog.operation_id).where(OperationLog.event_type == REMOVED_EVENT)
                ).all()
            )
            if exclude_removed and removed_ids:
                statement = statement.where(OperationQueue.id.not_in(removed_ids))
            rows = session.execute(statement).all()
            return [
                OperationRowDTO(
                    id=operation.id,
                    account_id=operation.account_id,
                    username=account.username,
                    profile_url=account.profile_url,
                    relevance_score=account.relevance_score,
                    operation_type=operation.operation_type,
                    status=operation.status,
                    reason=operation.reason,
                    source_provider=operation.source_provider,
                    created_at=operation.created_at,
                    started_at=operation.started_at,
                    completed_at=operation.completed_at,
                    result_message=operation.result_message,
                    error_message=operation.error_message,
                    queue_removed=operation.id in removed_ids,
                )
                for operation, account in rows
            ]

    def list_operation_logs(self, operation_id: int) -> list[OperationLogDTO]:
        """Return every recorded state transition / event for one operation."""
        with self._db.session() as session:
            rows = session.scalars(
                select(OperationLog)
                .where(OperationLog.operation_id == operation_id)
                .order_by(OperationLog.id)
            ).all()
            return [
                OperationLogDTO(
                    id=row.id,
                    operation_id=row.operation_id,
                    event_type=row.event_type,
                    previous_status=row.previous_status,
                    new_status=row.new_status,
                    details=row.details,
                    created_at=row.created_at,
                )
                for row in rows
            ]
