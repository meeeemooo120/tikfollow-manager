"""Data source provider contracts.

A provider declares which capabilities it *actually* supports and whether
those capabilities are backed by verified authorization. Nothing in the
application may assume a capability exists just because a provider exists.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol, runtime_checkable

from app.constants import (
    AUTHORIZATION_STATUSES,
    CAPABILITY_NAMES,
    AuthorizationStatus,
)


class ProviderError(Exception):
    """Base class for provider / data-source errors."""


class CapabilityNotSupportedError(ProviderError):
    """Raised when a provider is asked for a capability it does not declare."""


class ProviderSearchError(ProviderError):
    """A permitted source could not be searched (missing config, bad file, I/O).

    ``code`` is a stable machine-readable identifier (for example
    ``file_not_selected``) that the UI localises; ``message`` is for logs and
    developer-facing output.
    """

    def __init__(self, code: str, message: str | None = None) -> None:
        self.code = code
        super().__init__(message or code)


@dataclass(frozen=True)
class ProviderCapabilitySpec:
    """Declared state of a single provider capability."""

    capability_name: str
    is_supported: bool = False
    authorization_status: str = AuthorizationStatus.NOT_AUTHORIZED.value
    verified_at: datetime | None = None
    notes: str = ""

    def __post_init__(self) -> None:
        if self.capability_name not in CAPABILITY_NAMES:
            raise ValueError(f"Unknown capability: {self.capability_name!r}")
        if self.authorization_status not in AUTHORIZATION_STATUSES:
            raise ValueError(f"Unknown authorization status: {self.authorization_status!r}")
        # PRD section 12: a function is never enabled merely because it has a
        # name. Support requires verified authorization.
        if self.is_supported and self.authorization_status != AuthorizationStatus.AUTHORIZED.value:
            raise ValueError("A supported capability requires 'authorized' status")
        if self.is_supported and self.verified_at is None:
            raise ValueError("A supported capability requires a verified_at timestamp")


@dataclass(frozen=True)
class SearchRequest:
    """Single keyword query passed from the Search Manager to an adapter."""

    keyword: str
    language: str
    country: str = "all"
    target_account_type: str = "personal"
    field: str = "all"
    languages: tuple[str, ...] = ("ar", "en")


@dataclass(frozen=True)
class RawAccountRecord:
    """Unified record shape every discovery adapter must return.

    Adapters only fill fields the source really provides; absent data stays
    ``None`` and is never invented later.
    """

    username: str
    display_name: str | None = None
    bio: str | None = None
    country: str | None = None
    account_type: str | None = None  # source-provided hint: personal / business
    followers_count: int | None = None
    following_count: int | None = None
    profile_image_url: str | None = None
    observed_at: datetime | None = None


@runtime_checkable
class DataSourceProvider(Protocol):
    """Shape every data source adapter / connector must expose."""

    provider_name: str
    source_type: str
    authorization_status: str

    def is_enabled(self) -> bool: ...

    def capabilities(self) -> tuple[ProviderCapabilitySpec, ...]: ...

    def supports(self, capability_name: str) -> bool: ...

    def search(self, request: SearchRequest) -> Iterable[RawAccountRecord]: ...


class BaseProvider:
    """Convenience base class for providers."""

    provider_name: str = ""
    source_type: str = "unknown"
    authorization_status: str = AuthorizationStatus.NOT_AUTHORIZED.value

    def is_enabled(self) -> bool:
        return False

    def capabilities(self) -> tuple[ProviderCapabilitySpec, ...]:
        return ()

    def capability(self, capability_name: str) -> ProviderCapabilitySpec | None:
        for capability in self.capabilities():
            if capability.capability_name == capability_name:
                return capability
        return None

    def supports(self, capability_name: str) -> bool:
        capability = self.capability(capability_name)
        return bool(
            capability is not None
            and capability.is_supported
            and capability.authorization_status == AuthorizationStatus.AUTHORIZED.value
        )

    def search(self, request: SearchRequest) -> Iterable[RawAccountRecord]:
        raise CapabilityNotSupportedError(
            f"{self.provider_name or type(self).__name__} does not support account discovery"
        )
