"""Operation Manager tests (PRD sections 8–11): state machine, rules, logs."""

from __future__ import annotations

from datetime import datetime

import pytest
from sqlalchemy import select

from app.constants import SettingKey
from app.core.operation_manager import (
    AccountNotFoundError,
    ExecutionOutcome,
    OperationConflictError,
    OperationDTO,
    OperationManager,
    OperationNotFoundError,
    OperationStateError,
)
from app.database.models import DataSource, DiscoveredAccount, ProviderCapability

T0 = datetime(2026, 12, 22, 9, 0, 0)
REASON = "reason.inactive_public_data"


def _account(context, username: str = "alice.fb", **fields) -> int:
    values = dict(
        profile_url=f"https://www.tiktok.com/@{username}",
        relevance_score=80.0,
        classification="high",
    )
    values.update(fields)
    with context.database.session() as session:
        account = DiscoveredAccount(username=username, **values)
        session.add(account)
        session.flush()
        return account.id


def _manager(context, *, executor_resolver=None, clock=None) -> OperationManager:
    return OperationManager(
        context.database,
        settings=context.settings,
        providers=context.providers,
        clock=clock or (lambda: T0),
        executor_resolver=executor_resolver,
    )


def _authorize(context, operation_type: str = "follow") -> None:
    """Simulate a future verified official authorization (tests only)."""
    with context.database.session() as session:
        capability = session.scalar(
            select(ProviderCapability).where(
                ProviderCapability.provider_name == "official_tiktok",
                ProviderCapability.capability_name == operation_type,
            )
        )
        assert capability is not None
        capability.is_supported = True
        capability.authorization_status = "authorized"
        capability.verified_at = T0
        source = session.scalar(select(DataSource).where(DataSource.source_name == "official_tiktok"))
        assert source is not None
        source.authorization_status = "authorized"


def _deauthorize(context, operation_type: str = "follow") -> None:
    with context.database.session() as session:
        capability = session.scalar(
            select(ProviderCapability).where(
                ProviderCapability.provider_name == "official_tiktok",
                ProviderCapability.capability_name == operation_type,
            )
        )
        assert capability is not None
        capability.is_supported = False
        capability.authorization_status = "not_authorized"
        capability.verified_at = None
        source = session.scalar(select(DataSource).where(DataSource.source_name == "official_tiktok"))
        assert source is not None
        source.authorization_status = "not_authorized"


def _logs(context, operation_id: int) -> list[tuple]:
    return [
        (log.event_type, log.previous_status, log.new_status, log.details)
        for log in context.operations.list_operation_logs(operation_id)
    ]


def _expect_conflict(callable_, code: str) -> OperationConflictError:
    with pytest.raises(OperationConflictError) as excinfo:
        callable_()
    assert excinfo.value.code == code
    return excinfo.value


# ------------------------------------------------------------- preparation
def test_add_follow_without_authorization_prepares_unsupported_operation(context):
    account_id = _account(context)
    executor_calls: list = []
    manager = _manager(
        context,
        executor_resolver=lambda op_type: (executor_calls.append(op_type) or (lambda ctx: ExecutionOutcome(True))),
    )

    operation = manager.add_follow(account_id, reason="reason.added_from_discovery")

    assert isinstance(operation, OperationDTO)
    assert operation.operation_type == "follow"
    assert operation.status == "unsupported"
    assert operation.reason == "reason.added_from_discovery"
    assert operation.source_provider == "official_tiktok"
    assert operation.created_at == T0
    assert operation.started_at is None and operation.completed_at is None
    assert operation.result_message is None and operation.error_message is None
    # No executor is even consulted while the capability is not authorized.
    assert executor_calls == []

    rows = context.operations.list_operations("follow")
    assert [row.id for row in rows] == [operation.id]
    assert rows[0].username == "alice.fb"
    assert _logs(context, operation.id) == [
        ("created", None, "unsupported", "capability_not_authorized")
    ]
    assert context.operations.list_operation_logs(operation.id)[0].created_at == T0


def test_add_unfollow_requires_and_stores_reason(context):
    account_id = _account(context)
    manager = _manager(context)

    for blank in ("", "   ", None):
        with pytest.raises(OperationStateError) as excinfo:
            manager.add_unfollow(account_id, blank)  # type: ignore[arg-type]
        assert excinfo.value.code == "reason_required"
    assert context.operations.list_operations() == []

    operation = manager.add_unfollow(account_id, "  " + REASON + "  ")
    assert operation.operation_type == "unfollow"
    assert operation.status == "unsupported"
    assert operation.reason == REASON
    assert _logs(context, operation.id) == [
        ("created", None, "unsupported", "capability_not_authorized")
    ]

    custom = _account(context, "custom.reason")
    operation2 = manager.add_unfollow(custom, "سبب مخصص من المستخدم")
    assert operation2.reason == "سبب مخصص من المستخدم"


def test_invalid_operations_and_lookup_errors(context):
    manager = _manager(context)
    account_id = _account(context)

    with pytest.raises(OperationStateError) as excinfo:
        manager.add_operation("like", account_id)
    assert excinfo.value.code == "invalid_operation_type"

    with pytest.raises(AccountNotFoundError) as excinfo:
        manager.add_follow(999_999)
    assert excinfo.value.code == "account_not_found"

    for method in (
        manager.get_operation,
        manager.cancel_operation,
        manager.refresh_operation_status,
        manager.remove_from_queue,
        manager.retry_operation,
    ):
        with pytest.raises(OperationNotFoundError) as excinfo:
            method(424242)
        assert excinfo.value.code == "operation_not_found"

    with pytest.raises(OperationStateError) as excinfo:
        manager.set_queue_paused("like", True)
    assert excinfo.value.code == "invalid_operation_type"
    with pytest.raises(OperationStateError) as excinfo:
        manager.execute_pending("like")
    assert excinfo.value.code == "invalid_operation_type"
    assert manager.is_queue_paused("follow") is False
    assert manager.is_queue_paused("unfollow") is False


# -------------------------------------------------------- conflict rules
def test_duplicate_same_queue_is_rejected_until_entry_removed(context):
    account_id = _account(context)
    manager = _manager(context)
    first = manager.add_follow(account_id)

    conflict = _expect_conflict(lambda: manager.add_follow(account_id), "already_in_queue")
    assert conflict.existing_operation_id == first.id
    assert conflict.existing_type == "follow"
    assert conflict.existing_status == "unsupported"
    assert len(context.operations.list_operations()) == 1
    assert len(context.operations.list_operation_logs(first.id)) == 1  # rejected call did not log

    manager.remove_from_queue(first.id)
    second = manager.add_follow(account_id)
    assert second.id != first.id and second.status == "unsupported"

    history = context.operations.list_operations()
    assert [row.id for row in history] == [second.id, first.id]
    assert history[0].queue_removed is False and history[1].queue_removed is True
    assert [row.id for row in context.operations.list_operations("follow", exclude_removed=True)] == [
        second.id
    ]


def test_other_queue_conflict_for_prepared_operations(context):
    account_id = _account(context, "prepared.user")
    manager = _manager(context)

    follow_op = manager.add_follow(account_id)
    conflict = _expect_conflict(
        lambda: manager.add_unfollow(account_id, REASON), "other_queue_conflict"
    )
    assert conflict.existing_operation_id == follow_op.id
    assert conflict.existing_type == "follow"
    assert len(context.operations.list_operations()) == 1

    # Removing the prepared Follow entry from its queue (history kept)
    # releases the account for the Unfollow queue.
    manager.remove_from_queue(follow_op.id)
    unfollow_op = manager.add_unfollow(account_id, REASON)
    assert unfollow_op.operation_type == "unfollow" and unfollow_op.status == "unsupported"

    # The unresolved Unfollow entry now blocks a new Follow entry.
    _expect_conflict(lambda: manager.add_follow(account_id), "other_queue_conflict")
    manager.remove_from_queue(unfollow_op.id)
    third = manager.add_follow(account_id, reason="reason.added_from_discovery")
    assert third.operation_type == "follow"
    assert {row.id for row in context.operations.list_operations()} == {
        follow_op.id,
        unfollow_op.id,
        third.id,
    }


def test_active_operation_in_other_queue_blocks_until_cancelled(context):
    _authorize(context, "follow")
    _authorize(context, "unfollow")
    manager = _manager(context)
    account_id = _account(context, "active.user")

    follow_op = manager.add_follow(account_id)
    assert follow_op.status == "awaiting_authorized_provider"

    conflict = _expect_conflict(
        lambda: manager.add_unfollow(account_id, REASON), "other_queue_conflict"
    )
    assert conflict.existing_operation_id == follow_op.id
    assert conflict.existing_status == "awaiting_authorized_provider"
    _expect_conflict(lambda: manager.add_follow(account_id), "already_in_queue")

    cancelled = manager.cancel_operation(follow_op.id)
    assert cancelled.status == "cancelled"

    # Transition rule: after cancelling the Follow request, the Unfollow queue
    # accepts the account even though the cancelled entry is still listed.
    unfollow_op = manager.add_unfollow(account_id, "reason.manual_unfollow_choice")
    assert unfollow_op.operation_type == "unfollow"
    assert unfollow_op.status == "awaiting_authorized_provider"
    _expect_conflict(lambda: manager.add_follow(account_id), "other_queue_conflict")

    # Cancelling Unfollow still leaves the old cancelled Follow entry in the
    # Follow queue list → a second Follow entry would duplicate the list.
    manager.cancel_operation(unfollow_op.id)
    _expect_conflict(lambda: manager.add_follow(account_id), "already_in_queue")
    manager.remove_from_queue(follow_op.id)
    new_follow = manager.add_follow(account_id)
    assert new_follow.status == "awaiting_authorized_provider"
    assert new_follow.id not in (follow_op.id, unfollow_op.id)


def test_succeeded_follow_blocks_silent_rerun_but_allows_unfollow(context):
    _authorize(context, "follow")
    executor = lambda ctx: ExecutionOutcome(confirmed=True)  # noqa: E731
    manager = _manager(context, executor_resolver=lambda op_type: executor)
    account_id = _account(context, "followed.user")

    follow_op = manager.add_follow(account_id)
    assert follow_op.status == "succeeded"

    # Same queue: the entry is still listed → duplicate rejected.
    _expect_conflict(lambda: manager.add_follow(account_id), "already_in_queue")

    # Once removed from the list, a succeeded operation is never silently re-run.
    manager.remove_from_queue(follow_op.id)
    with pytest.raises(OperationStateError) as excinfo:
        manager.add_follow(account_id)
    assert excinfo.value.code == "already_succeeded"

    # Unfollowing an account that was followed successfully is allowed.
    unfollow_op = manager.add_unfollow(account_id, "reason.manual_unfollow_choice")
    assert unfollow_op.operation_type == "unfollow"
    assert unfollow_op.status == "unsupported"  # unfollow capability is not authorized
    assert len(context.operations.list_operations()) == 2


# ------------------------------------------------------- execution & safety
@pytest.mark.parametrize(
    ("executor", "expected_status", "expected_error"),
    [
        (lambda ctx: ExecutionOutcome(confirmed=True), "succeeded", None),
        (
            lambda ctx: ExecutionOutcome(
                confirmed=True, result_message="confirmed_by_authorized_provider"
            ),
            "succeeded",
            None,
        ),
        (
            lambda ctx: ExecutionOutcome(confirmed=False, error_message="provider_rejected"),
            "failed",
            "provider_rejected",
        ),
        (lambda ctx: ExecutionOutcome(confirmed=False), "failed", "unconfirmed_result"),
        (lambda ctx: True, "failed", "unconfirmed_result"),
        (lambda ctx: {"confirmed": True}, "failed", "unconfirmed_result"),
    ],
)
def test_execution_requires_trusted_confirmation(context, executor, expected_status, expected_error):
    _authorize(context, "follow")
    account_id = _account(context, "trusted.user")
    manager = _manager(context, executor_resolver=lambda op_type: executor)

    operation = manager.add_follow(account_id, reason="reason.added_from_discovery")

    assert operation.status == expected_status
    assert operation.started_at == T0 and operation.completed_at == T0
    if expected_status == "succeeded":
        assert operation.error_message is None
        assert operation.result_message == "confirmed_by_authorized_provider"
    else:
        assert operation.result_message is None
        assert operation.error_message == expected_error
    assert _logs(context, operation.id) == [
        ("created", None, "queued", "capability_authorized"),
        ("transition", "queued", "processing", "execution_started"),
        (
            "transition",
            "processing",
            expected_status,
            "execution_confirmed" if expected_status == "succeeded" else "execution_failed",
        ),
    ]


def test_executor_exception_is_recorded_as_failed(context):
    _authorize(context, "follow")

    def crashing_executor(ctx):
        raise RuntimeError("boom")

    manager = _manager(context, executor_resolver=lambda op_type: crashing_executor)
    operation = manager.add_follow(_account(context))

    assert operation.status == "failed"
    assert operation.error_message == "executor_exception"
    assert operation.result_message is None
    assert [log[3] for log in _logs(context, operation.id)] == [
        "capability_authorized",
        "execution_started",
        "execution_failed",
    ]


def test_executor_receives_full_operation_context(context):
    _authorize(context, "follow")
    seen = []

    def executor(op_context):
        seen.append(op_context)
        return ExecutionOutcome(confirmed=True)

    account_id = _account(context, "context.user")
    manager = _manager(context, executor_resolver=lambda op_type: executor if op_type == "follow" else None)
    operation = manager.add_follow(account_id, reason="reason.added_from_discovery")

    assert len(seen) == 1
    op_context = seen[0]
    assert op_context.operation_id == operation.id
    assert op_context.account_id == account_id
    assert op_context.username == "context.user"
    assert op_context.profile_url == "https://www.tiktok.com/@context.user"
    assert op_context.operation_type == "follow"
    assert op_context.reason == "reason.added_from_discovery"


def test_authorized_capability_without_executor_waits_for_provider(context):
    _authorize(context, "follow")
    manager = _manager(context)
    operation = manager.add_follow(_account(context, "waiting.user"))

    assert operation.status == "awaiting_authorized_provider"
    assert operation.started_at is None and operation.completed_at is None
    assert _logs(context, operation.id) == [
        ("created", None, "queued", "capability_authorized"),
        ("transition", "queued", "awaiting_authorized_provider", "no_executor_available"),
    ]

    refreshed = manager.refresh_operation_status(operation.id)
    assert refreshed.status == "awaiting_authorized_provider"
    assert _logs(context, operation.id)[-1] == (
        "status_checked",
        "awaiting_authorized_provider",
        "awaiting_authorized_provider",
        "capability_authorized",
    )


# -------------------------------------------------------------- cancellation
def test_cancel_rules_and_history(context):
    _authorize(context, "follow")
    manager = _manager(context)
    operation = manager.add_follow(_account(context, "cancel.user"))
    assert operation.status == "awaiting_authorized_provider"

    with pytest.raises(OperationStateError) as excinfo:
        manager.remove_from_queue(operation.id)
    assert excinfo.value.code == "active_operation"

    cancelled = manager.cancel_operation(operation.id)
    assert cancelled.status == "cancelled"
    assert cancelled.started_at is None and cancelled.completed_at is None
    assert _logs(context, operation.id)[-1] == (
        "transition",
        "awaiting_authorized_provider",
        "cancelled",
        "cancelled_by_user",
    )
    with pytest.raises(OperationStateError) as excinfo:
        manager.cancel_operation(operation.id)
    assert excinfo.value.code == "not_cancellable"

    # The cancelled row remains listed in the queue until explicitly removed.
    assert [row.id for row in context.operations.list_operations("follow", exclude_removed=True)] == [
        operation.id
    ]
    manager.remove_from_queue(operation.id)
    assert context.operations.list_operations("follow", exclude_removed=True) == []
    assert [row.id for row in context.operations.list_operations()] == [operation.id]


def test_unsupported_operation_is_not_cancellable_or_retryable(context):
    manager = _manager(context)
    operation = manager.add_follow(_account(context, "unsupported.user"))

    with pytest.raises(OperationStateError) as excinfo:
        manager.cancel_operation(operation.id)
    assert excinfo.value.code == "not_cancellable"
    with pytest.raises(OperationStateError) as excinfo:
        manager.retry_operation(operation.id)
    assert excinfo.value.code == "not_retryable"
    assert _logs(context, operation.id) == [
        ("created", None, "unsupported", "capability_not_authorized")
    ]


# ------------------------------------------------------ remove / refresh
def test_remove_from_queue_is_idempotent_and_never_deletes_history(context):
    manager = _manager(context)
    operation = manager.add_follow(_account(context, "remove.user"))

    assert manager.remove_from_queue(operation.id).id == operation.id
    assert manager.remove_from_queue(operation.id).id == operation.id  # idempotent

    logs = context.operations.list_operation_logs(operation.id)
    assert [log.event_type for log in logs] == ["created", "removed_from_queue"]
    removed_log = logs[-1]
    assert (removed_log.previous_status, removed_log.new_status, removed_log.details) == (
        "unsupported",
        "unsupported",
        "removed_by_user",
    )
    assert context.operations.list_operations("follow", exclude_removed=True) == []
    history = context.operations.list_operations()
    assert len(history) == 1 and history[0].queue_removed is True
    assert manager.get_operation(operation.id).status == "unsupported"
    with context.database.session() as session:
        from app.database.models import OperationQueue

        assert session.get(OperationQueue, operation.id) is not None


def test_refresh_operation_status_transitions(context):
    manager = _manager(context)
    operation = manager.add_follow(_account(context, "refresh.user"))
    assert operation.status == "unsupported"

    # Still unauthorized → only a status check is recorded.
    assert manager.refresh_operation_status(operation.id).status == "unsupported"
    assert _logs(context, operation.id)[-1] == (
        "status_checked",
        "unsupported",
        "unsupported",
        "capability_still_unsupported",
    )

    # Capability becomes verified + authorized but no executor exists yet.
    _authorize(context, "follow")
    awaiting = manager.refresh_operation_status(operation.id)
    assert awaiting.status == "awaiting_authorized_provider"
    all_logs = _logs(context, operation.id)
    assert ("transition", "unsupported", "queued", "capability_now_supported") in all_logs
    assert ("transition", "queued", "awaiting_authorized_provider", "no_executor_available") in all_logs

    # With an executor, success still requires a trusted confirmation.
    executed: list[int] = []

    def executor(op_context):
        executed.append(op_context.operation_id)
        return ExecutionOutcome(confirmed=True)

    manager._executor_resolver = lambda op_type: executor
    succeeded = manager.refresh_operation_status(operation.id)
    assert succeeded.status == "succeeded" and executed == [operation.id]

    with pytest.raises(OperationStateError) as excinfo:
        manager.refresh_operation_status(operation.id)
    assert excinfo.value.code == "not_refreshable"


def test_capability_loss_moves_waiting_operation_back_to_unsupported(context):
    _authorize(context, "follow")
    manager = _manager(context)
    operation = manager.add_follow(_account(context, "lost.user"))
    assert operation.status == "awaiting_authorized_provider"

    _deauthorize(context, "follow")
    refreshed = manager.refresh_operation_status(operation.id)
    assert refreshed.status == "unsupported"
    assert _logs(context, operation.id)[-1] == (
        "transition",
        "awaiting_authorized_provider",
        "unsupported",
        "capability_unavailable",
    )


def test_refresh_rejects_finished_operations(context):
    _authorize(context, "follow")
    manager = _manager(context)

    failed_executor = lambda ctx: ExecutionOutcome(confirmed=False, error_message="provider_rejected")  # noqa: E731
    failing = _manager(context, executor_resolver=lambda op_type: failed_executor)
    failed = failing.add_follow(_account(context, "failed.finished"))
    with pytest.raises(OperationStateError) as excinfo:
        manager.refresh_operation_status(failed.id)
    assert excinfo.value.code == "not_refreshable"

    cancelled_candidate = manager.add_follow(_account(context, "cancelled.finished"))
    manager.cancel_operation(cancelled_candidate.id)
    with pytest.raises(OperationStateError) as excinfo:
        manager.refresh_operation_status(cancelled_candidate.id)
    assert excinfo.value.code == "not_refreshable"


# ----------------------------------------------------------------- retry
def test_retry_failed_operation_creates_new_attempt_and_keeps_history(context):
    _authorize(context, "follow")
    rejected = lambda ctx: ExecutionOutcome(confirmed=False, error_message="provider_rejected")  # noqa: E731
    manager = _manager(context, executor_resolver=lambda op_type: rejected)
    account_id = _account(context, "retry.user")

    failed = manager.add_follow(account_id, reason="reason.added_from_discovery")
    assert failed.status == "failed" and failed.error_message == "provider_rejected"

    confirmed = lambda ctx: ExecutionOutcome(confirmed=True)  # noqa: E731
    manager._executor_resolver = lambda op_type: confirmed
    retried = manager.retry_operation(failed.id)

    assert retried.id != failed.id
    assert retried.operation_type == "follow"
    assert retried.reason == "reason.added_from_discovery"
    assert retried.status == "succeeded"

    history = context.operations.list_operations()
    assert [row.id for row in history] == [retried.id, failed.id]
    assert history[0].queue_removed is False and history[1].queue_removed is True
    assert [row.id for row in context.operations.list_operations("follow", exclude_removed=True)] == [
        retried.id
    ]
    assert _logs(context, failed.id)[-1] == (
        "removed_from_queue",
        "failed",
        "failed",
        "replaced_by_retry",
    )
    assert _logs(context, retried.id) == [
        ("created", None, "queued", f"retry_of:{failed.id}"),
        ("transition", "queued", "processing", "execution_started"),
        ("transition", "processing", "succeeded", "execution_confirmed"),
    ]


def test_retry_rejects_non_failed_operations(context):
    _authorize(context, "follow")
    manager = _manager(context)

    waiting = manager.add_follow(_account(context, "waiting.retry"))
    manager.cancel_operation(waiting.id)
    with pytest.raises(OperationStateError) as excinfo:
        manager.retry_operation(waiting.id)
    assert excinfo.value.code == "not_retryable"

    succeeded = _manager(
        context, executor_resolver=lambda op_type: (lambda ctx: ExecutionOutcome(confirmed=True))
    ).add_follow(_account(context, "succeeded.retry"))
    with pytest.raises(OperationStateError) as excinfo:
        manager.retry_operation(succeeded.id)
    assert excinfo.value.code == "not_retryable"


# ----------------------------------------------- execute pending / pause
def test_execute_pending_and_pause_resume(context):
    _authorize(context, "follow")
    _authorize(context, "unfollow")
    manager = _manager(context)
    op1 = manager.add_follow(_account(context, "pending.one"))
    op2 = manager.add_unfollow(_account(context, "pending.two"), REASON)
    assert op1.status == op2.status == "awaiting_authorized_provider"

    # No executor yet → nothing changes.
    assert manager.execute_pending() == []
    assert manager.get_operation(op1.id).status == "awaiting_authorized_provider"

    calls: list[tuple[str, str]] = []

    def executor(op_context):
        calls.append((op_context.operation_type, op_context.username))
        return ExecutionOutcome(confirmed=True)

    manager._executor_resolver = lambda op_type: executor
    done = manager.execute_pending()
    assert {item.id for item in done} == {op1.id, op2.id}
    assert all(item.status == "succeeded" for item in done)
    assert sorted(calls) == [("follow", "pending.one"), ("unfollow", "pending.two")]

    # Pausing the Follow queue keeps new operations queued and untouched.
    manager.set_queue_paused("follow", True)
    assert manager.is_queue_paused("follow") is True
    assert manager.is_queue_paused("unfollow") is False
    assert context.settings.get(SettingKey.FOLLOW_QUEUE_PAUSED.value) == "true"

    queued = manager.add_follow(_account(context, "paused.three"))
    assert queued.status == "queued" and queued.started_at is None
    assert manager.execute_pending() == []
    assert manager.get_operation(queued.id).status == "queued"

    manager.set_queue_paused("follow", False)
    assert context.settings.get(SettingKey.FOLLOW_QUEUE_PAUSED.value) == "false"
    processed = manager.execute_pending()
    assert [item.id for item in processed] == [queued.id]
    assert processed[0].status == "succeeded"

    # Pending without an executor after resume → queued becomes awaiting.
    manager._executor_resolver = None
    assert manager.execute_pending() == []
    fresh = manager.add_follow(_account(context, "awaiting.after"))
    assert fresh.status == "awaiting_authorized_provider"


def test_paused_queue_state_is_persisted_for_new_manager_instances(context):
    manager = _manager(context)
    manager.set_queue_paused("unfollow", True)
    reopened = _manager(context)
    assert reopened.is_queue_paused("unfollow") is True
    assert reopened.is_queue_paused("follow") is False
    assert context.settings.get(SettingKey.UNFOLLOW_QUEUE_PAUSED.value) == "true"


# ------------------------------------------------- dashboard visibility link
def test_queue_visibility_affects_dashboard_counts_but_not_history(context):
    manager = _manager(context)
    op_f = manager.add_follow(_account(context, "dash.follow"))
    op_u = manager.add_unfollow(_account(context, "dash.unfollow"), REASON)

    stats = context.dashboard.get_stats()
    assert stats.follow_queue_count == 1 and stats.unfollow_queue_count == 1
    assert stats.unsupported_operations == 2

    manager.remove_from_queue(op_f.id)
    stats = context.dashboard.get_stats()
    assert stats.follow_queue_count == 0 and stats.unfollow_queue_count == 1
    assert stats.unsupported_operations == 2
    assert {row.id for row in context.operations.list_operations()} == {op_f.id, op_u.id}
