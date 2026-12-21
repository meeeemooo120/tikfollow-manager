"""Data source providers known to the application."""

from __future__ import annotations

from app.providers.authorized_file_import import AuthorizedFileImportAdapter
from app.providers.base_provider import (
    BaseProvider,
    CapabilityNotSupportedError,
    DataSourceProvider,
    ProviderCapabilitySpec,
    ProviderError,
    ProviderSearchError,
    RawAccountRecord,
    SearchRequest,
)
from app.providers.official_connector import OfficialTikTokProvider

#: Provider classes registered in the database (capability manifests).
BUILTIN_PROVIDERS: tuple[type[BaseProvider], ...] = (
    OfficialTikTokProvider,
    AuthorizedFileImportAdapter,
)

# Public / authorized third-party network data sources will be registered
# here in a later phase. Each one is an independent adapter; no scraping
# adapter is included.
BUILTIN_PROVIDER_NAMES: tuple[str, ...] = tuple(cls.provider_name for cls in BUILTIN_PROVIDERS)


def get_builtin_providers() -> tuple[BaseProvider, ...]:
    """Return manifest-only providers used for seeding ``data_sources``."""
    return tuple(provider_cls() for provider_cls in BUILTIN_PROVIDERS)


def build_runtime_adapters(file_path: str | None = None) -> list[BaseProvider]:
    """Build the adapters used for one discovery run."""
    return [
        OfficialTikTokProvider(),
        AuthorizedFileImportAdapter(file_path=file_path),
    ]


__all__ = [
    "AuthorizedFileImportAdapter",
    "BaseProvider",
    "BUILTIN_PROVIDERS",
    "BUILTIN_PROVIDER_NAMES",
    "CapabilityNotSupportedError",
    "DataSourceProvider",
    "OfficialTikTokProvider",
    "ProviderCapabilitySpec",
    "ProviderError",
    "ProviderSearchError",
    "RawAccountRecord",
    "SearchRequest",
    "build_runtime_adapters",
    "get_builtin_providers",
]
