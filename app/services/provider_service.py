"""Read-only provider / data-source status queries."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select

from app.constants import OPERATION_TYPES, AuthorizationStatus
from app.database.database import Database
from app.database.models import DataSource, ProviderCapability
from app.providers.official_tiktok import OfficialTikTokProvider

OFFICIAL_PROVIDER_NAME = OfficialTikTokProvider.provider_name


@dataclass(frozen=True)
class CapabilityInfo:
    provider_name: str
    capability_name: str
    is_supported: bool
    authorization_status: str
    verified_at: datetime | None
    notes: str | None


@dataclass(frozen=True)
class DataSourceInfo:
    id: int
    source_name: str
    source_type: str
    enabled: bool
    authorization_status: str
    last_checked_at: datetime | None
    last_error: str | None
    created_at: datetime


class ProviderService:
    def __init__(self, db: Database) -> None:
        self._db = db

    def list_capabilities(self, provider_name: str = OFFICIAL_PROVIDER_NAME) -> list[CapabilityInfo]:
        with self._db.session() as session:
            rows = session.scalars(
                select(ProviderCapability)
                .where(ProviderCapability.provider_name == provider_name)
                .order_by(ProviderCapability.id)
            )
            return [
                CapabilityInfo(
                    provider_name=row.provider_name,
                    capability_name=row.capability_name,
                    is_supported=row.is_supported,
                    authorization_status=row.authorization_status,
                    verified_at=row.verified_at,
                    notes=row.notes,
                )
                for row in rows
            ]

    def list_data_sources(self) -> list[DataSourceInfo]:
        with self._db.session() as session:
            rows = session.scalars(select(DataSource).order_by(DataSource.id))
            return [
                DataSourceInfo(
                    id=row.id,
                    source_name=row.source_name,
                    source_type=row.source_type,
                    enabled=row.enabled,
                    authorization_status=row.authorization_status,
                    last_checked_at=row.last_checked_at,
                    last_error=row.last_error,
                    created_at=row.created_at,
                )
                for row in rows
            ]

    def is_capability_supported(self, capability_name: str) -> bool:
        """True only when the declared capability is supported and authorized."""
        with self._db.session() as session:
            row = session.scalar(
                select(ProviderCapability).where(
                    ProviderCapability.provider_name == OFFICIAL_PROVIDER_NAME,
                    ProviderCapability.capability_name == capability_name,
                )
            )
            return bool(
                row is not None
                and row.is_supported
                and row.authorization_status == AuthorizationStatus.AUTHORIZED.value
            )

    def is_operation_supported(self, operation_type: str) -> bool:
        """True only when a verified, authorized capability exists for the operation."""
        if operation_type not in OPERATION_TYPES:
            return False
        return self.is_capability_supported(operation_type)

    def any_execution_supported(self) -> bool:
        return any(self.is_operation_supported(operation_type) for operation_type in OPERATION_TYPES)
