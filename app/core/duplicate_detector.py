"""Username normalisation and in-run duplicate detection.

Persistent uniqueness is enforced by the database (``username`` unique).
This module adds normalisation and a fast in-memory guard so the same account
is not processed twice within one search run.
"""

from __future__ import annotations

from app.core.text_utils import canonical_profile_url, normalize_username


class DuplicateDetector:
    """Tracks normalised usernames already handled in the current run."""

    def __init__(self) -> None:
        self._seen: set[str] = set()

    def is_duplicate(self, normalized_username: str) -> bool:
        return normalized_username in self._seen

    def mark(self, normalized_username: str) -> None:
        self._seen.add(normalized_username)

    def clear(self) -> None:
        self._seen.clear()

    def __len__(self) -> int:
        return len(self._seen)


__all__ = ["DuplicateDetector", "canonical_profile_url", "normalize_username"]
