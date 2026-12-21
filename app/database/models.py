"""SQLAlchemy ORM models for the local SQLite database.

Tables follow PRD section 14. Integrity rules that must hold even if the UI
or services are bypassed are enforced at database level: unique normalised
usernames, valid enum values and a partial unique index that prevents two
active operations for the same account.
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    MetaData,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from app.constants import (
    ACCOUNT_TYPES,
    ACTIVE_OPERATION_STATUSES,
    AUTHORIZATION_STATUSES,
    KEYWORD_LANGUAGES,
    OPERATION_STATUSES,
    OPERATION_TYPES,
    RELEVANCE_CLASSES,
)

NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


def utcnow() -> datetime:
    """Return the current UTC time as a naive datetime (stored in SQLite)."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _in_clause(column: str, values: tuple[str, ...]) -> str:
    joined = ", ".join(f"'{value}'" for value in values)
    return f"{column} IN ({joined})"


ACTIVE_STATUS_SQL = _in_clause("status", ACTIVE_OPERATION_STATUSES)


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class SearchKeyword(Base):
    """Approved / user-defined search keywords (PRD 14.2)."""

    __tablename__ = "search_keywords"

    id: Mapped[int] = mapped_column(primary_key=True)
    # NOCASE collation makes "Follow Back" and "follow back" the same keyword.
    keyword: Mapped[str] = mapped_column(String(120, collation="NOCASE"), nullable=False, unique=True)
    language: Mapped[str] = mapped_column(String(8), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=text("1"))
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, onupdate=utcnow)

    __table_args__ = (
        CheckConstraint(_in_clause("language", KEYWORD_LANGUAGES), name="language_valid"),
        CheckConstraint("length(trim(keyword)) > 0", name="keyword_not_blank"),
    )


class DataSource(Base):
    """Registered data sources / providers (PRD 14.3)."""

    __tablename__ = "data_sources"

    id: Mapped[int] = mapped_column(primary_key=True)
    source_name: Mapped[str] = mapped_column(String(80), nullable=False, unique=True)
    source_type: Mapped[str] = mapped_column(String(40), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text("0"))
    authorization_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="not_authorized", server_default=text("'not_authorized'")
    )
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)

    accounts: Mapped[list["DiscoveredAccount"]] = relationship(back_populates="source")

    __table_args__ = (
        CheckConstraint(_in_clause("authorization_status", AUTHORIZATION_STATUSES), name="authorization_status_valid"),
    )


class DiscoveredAccount(Base):
    """Discovered TikTok account (PRD 14.1)."""

    __tablename__ = "discovered_accounts"

    id: Mapped[int] = mapped_column(primary_key=True)
    # Stored normalised (lowercase, no leading @, no URL). Uniqueness is enforced here.
    username: Mapped[str] = mapped_column(String(64, collation="NOCASE"), nullable=False, unique=True, index=True)
    display_name: Mapped[str | None] = mapped_column(String(160), nullable=True)
    profile_url: Mapped[str | None] = mapped_column(String(300), nullable=True)
    bio: Mapped[str | None] = mapped_column(Text, nullable=True)
    country: Mapped[str | None] = mapped_column(String(8), nullable=True)
    account_type: Mapped[str | None] = mapped_column(String(16), nullable=True)
    followers_count: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    following_count: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    profile_image_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    source_id: Mapped[int | None] = mapped_column(
        ForeignKey("data_sources.id", ondelete="SET NULL"), nullable=True, index=True
    )
    discovery_keyword: Mapped[str | None] = mapped_column(String(120), nullable=True)
    relevance_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    classification: Mapped[str | None] = mapped_column(String(16), nullable=True)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, onupdate=utcnow)

    source: Mapped[DataSource | None] = relationship(back_populates="accounts")
    operations: Mapped[list["OperationQueue"]] = relationship(back_populates="account")

    __table_args__ = (
        CheckConstraint("length(username) > 0", name="username_not_blank"),
        CheckConstraint("username = lower(username)", name="username_normalized"),
        CheckConstraint(
            "account_type IS NULL OR " + _in_clause("account_type", ACCOUNT_TYPES),
            name="account_type_valid",
        ),
        CheckConstraint(
            "classification IS NULL OR " + _in_clause("classification", RELEVANCE_CLASSES),
            name="classification_valid",
        ),
        CheckConstraint(
            "followers_count IS NULL OR followers_count >= 0", name="followers_count_non_negative"
        ),
        CheckConstraint(
            "following_count IS NULL OR following_count >= 0", name="following_count_non_negative"
        ),
        CheckConstraint(
            "relevance_score IS NULL OR (relevance_score >= 0 AND relevance_score <= 100)",
            name="relevance_score_range",
        ),
    )


class OperationQueue(Base):
    """Queued / executed Follow and Unfollow operations (PRD 14.4, 11).

    The partial unique index ``uq_operation_queue_active_account`` guarantees
    that an account can never have two active operations at the same time.
    This enforces both "no duplicate queue entry" and "no Follow/Unfollow
    conflict" rules from PRD section 10.
    """

    __tablename__ = "operation_queue"

    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(
        ForeignKey("discovered_accounts.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    operation_type: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(
        String(40), nullable=False, default="queued", server_default=text("'queued'")
    )
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_provider: Mapped[str | None] = mapped_column(String(80), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    result_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    account: Mapped[DiscoveredAccount] = relationship(back_populates="operations")
    logs: Mapped[list["OperationLog"]] = relationship(
        back_populates="operation", cascade="all, delete-orphan"
    )

    __table_args__ = (
        CheckConstraint(_in_clause("operation_type", OPERATION_TYPES), name="operation_type_valid"),
        CheckConstraint(_in_clause("status", OPERATION_STATUSES), name="status_valid"),
        Index(
            "uq_operation_queue_active_account",
            "account_id",
            unique=True,
            sqlite_where=text(ACTIVE_STATUS_SQL),
        ),
        Index("ix_operation_queue_status", "status"),
        Index("ix_operation_queue_operation_type", "operation_type"),
    )


class OperationLog(Base):
    """Immutable audit trail of every operation state transition (PRD 14.5)."""

    __tablename__ = "operation_logs"

    id: Mapped[int] = mapped_column(primary_key=True)
    operation_id: Mapped[int] = mapped_column(
        ForeignKey("operation_queue.id", ondelete="CASCADE"), nullable=False, index=True
    )
    event_type: Mapped[str] = mapped_column(String(40), nullable=False)
    previous_status: Mapped[str | None] = mapped_column(String(40), nullable=True)
    new_status: Mapped[str | None] = mapped_column(String(40), nullable=True)
    details: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow)

    operation: Mapped[OperationQueue] = relationship(back_populates="logs")

    __table_args__ = (
        CheckConstraint(
            "previous_status IS NULL OR " + _in_clause("previous_status", OPERATION_STATUSES),
            name="previous_status_valid",
        ),
        CheckConstraint(
            "new_status IS NULL OR " + _in_clause("new_status", OPERATION_STATUSES),
            name="new_status_valid",
        ),
    )


class AppSetting(Base):
    """Key/value application settings (PRD 14.6)."""

    __tablename__ = "app_settings"

    id: Mapped[int] = mapped_column(primary_key=True)
    setting_key: Mapped[str] = mapped_column(String(80), nullable=False, unique=True)
    setting_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=utcnow, onupdate=utcnow)


class ProviderCapability(Base):
    """Declared capabilities of a provider (PRD 14.7, 12)."""

    __tablename__ = "provider_capabilities"

    id: Mapped[int] = mapped_column(primary_key=True)
    provider_name: Mapped[str] = mapped_column(String(80), nullable=False)
    capability_name: Mapped[str] = mapped_column(String(60), nullable=False)
    is_supported: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text("0"))
    authorization_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="not_authorized", server_default=text("'not_authorized'")
    )
    verified_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        UniqueConstraint("provider_name", "capability_name", name="uq_provider_capability"),
        CheckConstraint(_in_clause("authorization_status", AUTHORIZATION_STATUSES), name="authorization_status_valid"),
    )
