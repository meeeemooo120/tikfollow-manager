"""Central Operation Manager for Follow / Unfollow operations (PRD §10–11).

Responsibilities
----------------
* Create operations only after validating conflict rules:
  - one active operation per account (matches the DB partial unique index),
  - no duplicate membership in the same queue,
  - an account with an active operation in the other queue must have it
    cancelled first,
  - a succeeded operation is never re-run automatically.
* Prepare the queue and declare ``unsupported`` when no verified, authorized
  official capability exists. Execution is attempted **only** when
  :class:`ProviderService` reports the capability as supported + authorized
  and an executor has been registered.
* A trusted confirmation is mandatory for ``succeeded``; anything else
  (unconfirmed result, exception, rejection) is recorded as ``failed``.
* Every creation, transition, status check, removal and retry attempt is
  appended to ``operation_logs``. Removing an item from a queue or retrying a
  failed operation never deletes historical rows.
* Pause / resume state of each queue is persisted in ``app_settings``.

In production the official connector declares no authorized Follow/Unfollow
capability and no executor is registered, so operations stay ``unsupported``
and nothing is ever sent to TikTok.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.constants import (
    ACTIVE_OPERATION_STATUSES,
    OPERATION_TYPES,
    OperationStatus,
    OperationType,
    SettingKey,
)
from app.core.text_utils import canonical_profile_url
from app.database.database import Database
from app.database.models import DiscoveredAccount, OperationLog, OperationQueue, utcnow
from app.services.provider_service import OFFICIAL_PROVIDER_NAME, ProviderService
from app.services.settings_service import SettingsService

logger = logging.getLogger(__name__)

TERMINAL_STATUSES: tuple[str, ...] = tuple(
    status.value
    for status in OperationStatus
    if status.value not in ACTIVE_OPERATION_STATUSES
)


# --------------------------------------------------------------------- errors
class OperationError(Exception):
    """Base error with a stable machine-readable ``code``."""

    def __init__(self, code: str, message: str | None = None) -> None:
        self.code = code
        super().__init__(message or code)


class AccountNotFoundError(OperationError):
    def __init__(self, account_id: int) -> None:
        self.account_id = account_id
        super().__init__("account_not_found", f"Account {account_id} does not exist")


class OperationNotFoundError(OperationError):
    def __init__(self, operation_id: int) -> None:
        self.operation_id = operation_id
        super().__init__("operation_not_found", f"Operation {operation_id} does not exist")


class OperationConflictError(OperationError):
    """A queue conflict rule rejected the requested operation."""

    def __init__(
        self,
        code: str,
        *,
        existing_operation_id: int | None = None,
        existing_type: str | None = None,
        existing_status: str | None = None,
    ) -> None:
        self.existing_operation_id = existing_operation_id
        self.existing_type = existing_type
        self.existing_status = existing_status
        super().__init__(code, f"Operation conflict: {code}")


class OperationStateError(OperationError):
    """The requested action is invalid for the current state / input."""


# ----------------------------------------------------------------------- DTOs
@dataclass(frozen=True)
class OperationDTO:
    id: int
    account_id: int
    operation_type: str
    status: str
    reason: str | None
    source_provider: str | None
    created_at: datetime
    started_at: datetime | None
    completed_at: datetime | None
    result_message: str | None
    error_message: str | None


@dataclass(frozen=True)
class OperationExecutionContext:
    """Everything a future official executor needs for one operation."""

    operation_id: int
    account_id: int
    username: str
    profile_url: str | None
    operation_type: str
    reason: str | None


@dataclass(frozen=True)
class ExecutionOutcome:
    """Result returned by an executor.

    Only ``confirmed=True`` from a trusted execution handler may mark an
    operation as ``succeeded`` (PRD §10.6, §11).
    """

    confirmed: bool = False
    result_message: str | None = None
    error_message: str | None = None


OperationExecutor = Callable[[OperationExecutionContext], ExecutionOutcome]
ExecutorResolver = Callable[[str], OperationExecutor | None]


def _to_dto(operation: OperationQueue) -> OperationDTO:
    return OperationDTO(
        id=operation.id,
        account_id=operation.account_id,
        operation_type=operation.operation_type,
        status=operation.status,
        reason=operation.reason,
        source_provider=operation.source_provider,
        created_at=operation.created_at,
        started_at=operation.started_at,
        completed_at=operation.completed_at,
        result_message=operation.result_message,
        error_message=operation.error_message,
    )


class OperationManager:
    def __init__(
        self,
        database: Database,
        *,
        settings: SettingsService | None = None,
        providers: ProviderService | None = None,
        clock: Callable[[], datetime] = utcnow,
        executor_resolver: ExecutorResolver | None = None,
    ) -> None:
        self._db = database
        self._settings = settings or SettingsService(database)
        self._providers = providers or ProviderService(database)
        self._clock = clock
        # No executor is registered in production: Follow/Unfollow execution
        # is not implemented because the official connector declares no
        # authorized capability for it. Phase 4 can inject a real executor.
        self._executor_resolver = executor_resolver

    # ------------------------------------------------------- queue pause API
    @staticmethod
    def _pause_key(operation_type: str) -> str:
        if operation_type == OperationType.FOLLOW.value:
            return SettingKey.FOLLOW_QUEUE_PAUSED.value
        if operation_type == OperationType.UNFOLLOW.value:
            return SettingKey.UNFOLLOW_QUEUE_PAUSED.value
        raise OperationStateError("invalid_operation_type", f"Unsupported operation type: {operation_type!r}")

    def is_queue_paused(self, operation_type: str) -> bool:
        raw = self._settings.get(self._pause_key(operation_type), "false") or "false"
        return raw.strip().lower() in {"1", "true", "yes", "on"}

    def set_queue_paused(self, operation_type: str, paused: bool) -> None:
        self._settings.set(self._pause_key(operation_type), "true" if paused else "false")

    # ------------------------------------------------------------ public API
    def get_operation(self, operation_id: int) -> OperationDTO:
        with self._db.session() as session:
            operation = session.get(OperationQueue, operation_id)
            if operation is None:
                raise OperationNotFoundError(operation_id)
            return _to_dto(operation)

    def add_follow(self, account_id: int, reason: str | None = None) -> OperationDTO:
        return self.add_operation(OperationType.FOLLOW.value, account_id, reason=reason)

    def add_unfollow(self, account_id: int, reason: str) -> OperationDTO:
        return self.add_operation(OperationType.UNFOLLOW.value, account_id, reason=reason)

    def add_operation(
        self, operation_type: str, account_id: int, reason: str | None = None
    ) -> OperationDTO:
        """Prepare a new operation in the Follow/Unfollow queue after validation."""
        if operation_type not in OPERATION_TYPES:
            raise OperationStateError("invalid_operation_type", f"Unsupported type: {operation_type!r}")
        reason_value = reason.strip() if isinstance(reason, str) and reason.strip() else None
        try:
            with self._db.session() as session:
                account = session.get(DiscoveredAccount, account_id)
                if account is None:
                    raise AccountNotFoundError(account_id)
                return self._create_operation(
                    session, account, operation_type, reason_value, now=self._clock()
                )
        except IntegrityError as exc:
            # The partial unique index is the last line of defence against
            # concurrent creation of two active operations for one account.
            raise OperationConflictError("already_in_queue") from exc

    def cancel_operation(self, operation_id: int) -> OperationDTO:
        """Cancel an active request before it is executed."""
        with self._db.session() as session:
            operation = self._get(session, operation_id)
            if operation.status not in (
                OperationStatus.QUEUED.value,
                OperationStatus.AWAITING_AUTHORIZED_PROVIDER.value,
            ):
                raise OperationStateError("not_cancellable", f"Cannot cancel operation in status {operation.status!r}")
            self._transition(
                session,
                operation,
                OperationStatus.CANCELLED.value,
                detail="cancelled_by_user",
                now=self._clock(),
            )
            session.flush()
            return _to_dto(operation)

    def refresh_operation_status(self, operation_id: int) -> OperationDTO:
        """Re-check the provider capability for an unsupported/active operation.

        In production the capability stays unsupported, so the status does not
        change; the check itself is recorded in ``operation_logs``. If a
        verified capability becomes available in the future, an unsupported
        operation moves to ``queued`` and may only reach ``succeeded`` through
        an executor returning a trusted confirmation.
        """
        allowed = (
            OperationStatus.UNSUPPORTED.value,
            OperationStatus.QUEUED.value,
            OperationStatus.AWAITING_AUTHORIZED_PROVIDER.value,
        )
        with self._db.session() as session:
            operation = self._get(session, operation_id)
            if operation.status not in allowed:
                raise OperationStateError("not_refreshable", f"Cannot refresh operation in status {operation.status!r}")
            account = session.get(DiscoveredAccount, operation.account_id)
            if account is None:
                raise AccountNotFoundError(operation.account_id)
            now = self._clock()
            supported = self._providers.is_operation_supported(operation.operation_type)

            if operation.status == OperationStatus.UNSUPPORTED.value:
                if supported:
                    previous = operation.status
                    operation.status = OperationStatus.QUEUED.value
                    self._log(
                        session,
                        operation,
                        event_type="transition",
                        previous_status=previous,
                        new_status=operation.status,
                        details="capability_now_supported",
                        now=now,
                    )
                    self._attempt_execute(session, operation, account, now)
                else:
                    self._log(
                        session,
                        operation,
                        event_type="status_checked",
                        previous_status=operation.status,
                        new_status=operation.status,
                        details="capability_still_unsupported",
                        now=now,
                    )
            else:  # queued / awaiting_authorized_provider
                if not supported:
                    previous = operation.status
                    operation.status = OperationStatus.UNSUPPORTED.value
                    self._log(
                        session,
                        operation,
                        event_type="transition",
                        previous_status=previous,
                        new_status=operation.status,
                        details="capability_unavailable",
                        now=now,
                    )
                else:
                    self._log(
                        session,
                        operation,
                        event_type="status_checked",
                        previous_status=operation.status,
                        new_status=operation.status,
                        details="capability_authorized",
                        now=now,
                    )
                    self._attempt_execute(session, operation, account, now)
            session.flush()
            return _to_dto(operation)

    def remove_from_queue(self, operation_id: int) -> OperationDTO:
        """Remove a finished/unsupported entry from its queue view.

        The operation row and its logs are kept forever (PRD §10.8); a
        ``removed_from_queue`` log event hides it from the queue pages.
        """
        with self._db.session() as session:
            operation = self._get(session, operation_id)
            if operation.status in ACTIVE_OPERATION_STATUSES:
                raise OperationStateError("active_operation", "Cancel the active operation before removing it from the queue")
            if not self._is_removed(session, operation.id):
                self._log(
                    session,
                    operation,
                    event_type="removed_from_queue",
                    previous_status=operation.status,
                    new_status=operation.status,
                    details="removed_by_user",
                    now=self._clock(),
                )
            session.flush()
            return _to_dto(operation)

    def retry_operation(self, operation_id: int) -> OperationDTO:
        """Re-prepare a failed operation as a new attempt (old history kept)."""
        with self._db.session() as session:
            operation = self._get(session, operation_id)
            if operation.status != OperationStatus.FAILED.value:
                raise OperationStateError("not_retryable", "Only failed operations can be re-prepared")
            account = session.get(DiscoveredAccount, operation.account_id)
            if account is None:
                raise AccountNotFoundError(operation.account_id)
            now = self._clock()
            if not self._is_removed(session, operation.id):
                self._log(
                    session,
                    operation,
                    event_type="removed_from_queue",
                    previous_status=operation.status,
                    new_status=operation.status,
                    details="replaced_by_retry",
                    now=now,
                )
            try:
                return self._create_operation(
                    session,
                    account,
                    operation.operation_type,
                    operation.reason,
                    now=now,
                    ignore_operation_id=operation.id,
                    created_details=f"retry_of:{operation.id}",
                )
            except IntegrityError as exc:
                raise OperationConflictError("already_in_queue") from exc

    def execute_pending(self, operation_type: str | None = None) -> list[OperationDTO]:
        """Process queued/awaiting operations when a verified executor exists.

        Paused queues are skipped. In production this is a no-op because no
        capability is authorized and no executor is registered.
        """
        types: tuple[str, ...]
        if operation_type is None:
            types = OPERATION_TYPES
        elif operation_type in OPERATION_TYPES:
            types = (operation_type,)
        else:
            raise OperationStateError("invalid_operation_type", f"Unsupported type: {operation_type!r}")

        with self._db.session() as session:
            pending_ids = list(
                session.scalars(
                    select(OperationQueue.id)
                    .where(
                        OperationQueue.operation_type.in_(types),
                        OperationQueue.status.in_(
                            (
                                OperationStatus.QUEUED.value,
                                OperationStatus.AWAITING_AUTHORIZED_PROVIDER.value,
                            )
                        ),
                    )
                    .order_by(OperationQueue.id)
                ).all()
            )

        processed: list[OperationDTO] = []
        for op_id in pending_ids:
            with self._db.session() as session:
                operation = session.get(OperationQueue, op_id)
                if operation is None or operation.status not in (
                    OperationStatus.QUEUED.value,
                    OperationStatus.AWAITING_AUTHORIZED_PROVIDER.value,
                ):
                    continue
                if self.is_queue_paused(operation.operation_type):
                    continue
                account = session.get(DiscoveredAccount, operation.account_id)
                if account is None:
                    continue
                before = operation.status
                self._attempt_execute(session, operation, account, self._clock())
                if operation.status != before or operation.started_at is not None:
                    session.flush()
                    processed.append(_to_dto(operation))
                else:
                    session.rollback()
        return processed

    # ------------------------------------------------------------- internals
    @staticmethod
    def _get(session: Session, operation_id: int) -> OperationQueue:
        operation = session.get(OperationQueue, operation_id)
        if operation is None:
            raise OperationNotFoundError(operation_id)
        return operation

    @staticmethod
    def _is_removed(session: Session, operation_id: int) -> bool:
        return (
            session.scalar(
                select(OperationLog.id).where(
                    OperationLog.operation_id == operation_id,
                    OperationLog.event_type == "removed_from_queue",
                )
            )
            is not None
        )

    @staticmethod
    def _removed_ids(session: Session) -> set[int]:
        return set(
            session.scalars(
                select(OperationLog.operation_id).where(OperationLog.event_type == "removed_from_queue")
            ).all()
        )

    def _validate_new_operation(
        self,
        session: Session,
        account: DiscoveredAccount,
        operation_type: str,
        reason: str | None,
        *,
        ignore_operation_id: int | None = None,
    ) -> None:
        if operation_type == OperationType.UNFOLLOW.value and not (reason and reason.strip()):
            raise OperationStateError("reason_required", "An unfollow reason must be recorded")

        existing = list(
            session.scalars(
                select(OperationQueue)
                .where(OperationQueue.account_id == account.id)
                .order_by(OperationQueue.id)
            ).all()
        )
        existing = [op for op in existing if op.id != ignore_operation_id]

        active = next((op for op in reversed(existing) if op.status in ACTIVE_OPERATION_STATUSES), None)
        if active is not None:
            code = "already_in_queue" if active.operation_type == operation_type else "other_queue_conflict"
            raise OperationConflictError(
                code,
                existing_operation_id=active.id,
                existing_type=active.operation_type,
                existing_status=active.status,
            )

        removed_ids = self._removed_ids(session)
        visible = [op for op in existing if op.id not in removed_ids]

        # Same queue: an account may never appear twice in the same queue list.
        same_type_visible = [op for op in visible if op.operation_type == operation_type]
        if same_type_visible:
            latest = same_type_visible[-1]
            raise OperationConflictError(
                "already_in_queue",
                existing_operation_id=latest.id,
                existing_type=latest.operation_type,
                existing_status=latest.status,
            )

        # Other queue: an entry blocks while unresolved (active, unsupported /
        # prepared, failed). Cancelled or succeeded operations satisfy the
        # "cancel or complete the previous operation first" rule.
        blocking_other = [
            op
            for op in visible
            if op.operation_type != operation_type
            and op.status
            not in (OperationStatus.CANCELLED.value, OperationStatus.SUCCEEDED.value)
        ]
        if blocking_other:
            latest = blocking_other[-1]
            raise OperationConflictError(
                "other_queue_conflict",
                existing_operation_id=latest.id,
                existing_type=latest.operation_type,
                existing_status=latest.status,
            )

        succeeded_same_type = [
            op
            for op in existing
            if op.operation_type == operation_type
            and op.status == OperationStatus.SUCCEEDED.value
        ]
        if succeeded_same_type:
            raise OperationStateError(
                "already_succeeded",
                "A succeeded operation is not re-run without a clear reason",
            )

    def _create_operation(
        self,
        session: Session,
        account: DiscoveredAccount,
        operation_type: str,
        reason: str | None,
        *,
        now: datetime,
        ignore_operation_id: int | None = None,
        created_details: str | None = None,
    ) -> OperationDTO:
        self._validate_new_operation(
            session, account, operation_type, reason, ignore_operation_id=ignore_operation_id
        )
        supported = self._providers.is_operation_supported(operation_type)
        initial_status = (
            OperationStatus.QUEUED.value if supported else OperationStatus.UNSUPPORTED.value
        )
        operation = OperationQueue(
            account_id=account.id,
            operation_type=operation_type,
            status=initial_status,
            reason=reason,
            source_provider=OFFICIAL_PROVIDER_NAME,
            created_at=now,
        )
        session.add(operation)
        session.flush()
        self._log(
            session,
            operation,
            event_type="created",
            previous_status=None,
            new_status=initial_status,
            details=created_details
            or ("capability_authorized" if supported else "capability_not_authorized"),
            now=now,
        )
        if supported:
            self._attempt_execute(session, operation, account, now)
        session.flush()
        return _to_dto(operation)

    @staticmethod
    def _log(
        session: Session,
        operation: OperationQueue,
        *,
        event_type: str,
        previous_status: str | None,
        new_status: str | None,
        details: str,
        now: datetime,
    ) -> None:
        session.add(
            OperationLog(
                operation_id=operation.id,
                event_type=event_type,
                previous_status=previous_status,
                new_status=new_status,
                details=details,
                created_at=now,
            )
        )

    def _transition(
        self,
        session: Session,
        operation: OperationQueue,
        new_status: str,
        *,
        detail: str,
        now: datetime,
    ) -> None:
        previous = operation.status
        operation.status = new_status
        self._log(
            session,
            operation,
            event_type="transition",
            previous_status=previous,
            new_status=new_status,
            details=detail,
            now=now,
        )

    def _attempt_execute(
        self,
        session: Session,
        operation: OperationQueue,
        account: DiscoveredAccount,
        now: datetime,
    ) -> None:
        if operation.status not in (
            OperationStatus.QUEUED.value,
            OperationStatus.AWAITING_AUTHORIZED_PROVIDER.value,
        ):
            return
        if self.is_queue_paused(operation.operation_type):
            return
        if not self._providers.is_operation_supported(operation.operation_type):
            # Authorization disappeared: never execute, fall back to Unsupported.
            self._transition(session, operation, OperationStatus.UNSUPPORTED.value, detail="capability_unavailable", now=now)
            return

        executor = (
            self._executor_resolver(operation.operation_type)
            if self._executor_resolver is not None
            else None
        )
        if executor is None:
            if operation.status == OperationStatus.QUEUED.value:
                self._transition(
                    session,
                    operation,
                    OperationStatus.AWAITING_AUTHORIZED_PROVIDER.value,
                    detail="no_executor_available",
                    now=now,
                )
            return

        previous = operation.status
        operation.status = OperationStatus.PROCESSING.value
        operation.started_at = operation.started_at or now
        self._log(
            session,
            operation,
            event_type="transition",
            previous_status=previous,
            new_status=OperationStatus.PROCESSING.value,
            details="execution_started",
            now=now,
        )

        context = OperationExecutionContext(
            operation_id=operation.id,
            account_id=account.id,
            username=account.username,
            profile_url=account.profile_url or canonical_profile_url(account.username),
            operation_type=operation.operation_type,
            reason=operation.reason,
        )
        try:
            outcome = executor(context)
        except Exception:
            logger.exception("Operation executor crashed for operation %s", operation.id)
            outcome = ExecutionOutcome(confirmed=False, error_message="executor_exception")

        confirmed = isinstance(outcome, ExecutionOutcome) and outcome.confirmed is True
        if confirmed:
            operation.status = OperationStatus.SUCCEEDED.value
            operation.result_message = outcome.result_message or "confirmed_by_authorized_provider"
            operation.error_message = None
            detail = "execution_confirmed"
        else:
            operation.status = OperationStatus.FAILED.value
            error_code = (
                outcome.error_message
                if isinstance(outcome, ExecutionOutcome) and outcome.error_message
                else "unconfirmed_result"
            )
            operation.error_message = error_code
            operation.result_message = None
            detail = "execution_failed"
        operation.completed_at = now
        self._log(
            session,
            operation,
            event_type="transition",
            previous_status=OperationStatus.PROCESSING.value,
            new_status=operation.status,
            details=detail,
            now=now,
        )


__all__ = [
    "AccountNotFoundError",
    "ExecutionOutcome",
    "OperationConflictError",
    "OperationDTO",
    "OperationError",
    "OperationExecutionContext",
    "OperationManager",
    "OperationNotFoundError",
    "OperationStateError",
    "TERMINAL_STATUSES",
]
