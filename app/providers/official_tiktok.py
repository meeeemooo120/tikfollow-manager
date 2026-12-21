"""Official TikTok provider manifest (compatibility module).

The provider manifest and the OAuth / Display API network layer now live in
:mod:`app.providers.official_connector`. This module re-exports the provider
class so existing imports keep working.
"""

from __future__ import annotations

from app.providers.official_connector import (
    OfficialConnectorConfig,
    OfficialTikTokConnector,
    OfficialTikTokProvider,
)

__all__ = [
    "OfficialConnectorConfig",
    "OfficialTikTokConnector",
    "OfficialTikTokProvider",
]
