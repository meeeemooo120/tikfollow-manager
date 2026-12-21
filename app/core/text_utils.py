"""Text normalisation helpers shared by providers, discovery and scoring."""

from __future__ import annotations

import re
import unicodedata

_WHITESPACE_RE = re.compile(r"\s+")
# Arabic diacritics (harakat), Quranic annotation marks and tatweel.
_ARABIC_MARKS_RE = re.compile(r"[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED\u0640]")
_USERNAME_RE = re.compile(r"^[a-z0-9._]{2,24}$")
_TIKTOK_URL_RE = re.compile(
    r"(?:https?://)?(?:www\.|m\.)?tiktok\.com/@([^/?#\s]+)", re.IGNORECASE
)
_INVISIBLE_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060\ufeff]")


def collapse_whitespace(text: str) -> str:
    """Trim and collapse every run of whitespace to a single space."""
    return _WHITESPACE_RE.sub(" ", text or "").strip()


def normalize_search_text(text: str | None) -> str:
    """Case/format-insensitive form used for keyword matching.

    Applies Unicode NFKC, removes Arabic diacritics and tatweel, folds common
    Arabic letter variants (أ/إ/آ → ا, ى → ي, ة → ه) and collapses whitespace.
    """
    if not text:
        return ""
    value = unicodedata.normalize("NFKC", str(text))
    value = _INVISIBLE_RE.sub("", value)
    value = _ARABIC_MARKS_RE.sub("", value)
    value = value.casefold()
    for source, target in (("أ", "ا"), ("إ", "ا"), ("آ", "ا"), ("ى", "ي"), ("ة", "ه")):
        value = value.replace(source, target)
    return collapse_whitespace(value)


def normalize_username(raw: str | None) -> str | None:
    """Normalise a TikTok username or profile URL; return ``None`` if invalid.

    Accepts ``@User.Name``, ``User.Name`` or a ``tiktok.com/@user`` URL and
    returns the lowercase username (2–24 chars of ``a-z 0-9 . _``). Anything
    else (other domains, spaces, too short/long, leading/trailing dots) is
    rejected rather than guessed.
    """
    if not isinstance(raw, str):
        return None
    text = _INVISIBLE_RE.sub("", raw).strip()
    if not text:
        return None
    match = _TIKTOK_URL_RE.search(text)
    if match:
        candidate = match.group(1)
    else:
        candidate = text
        lowered = candidate.lower()
        if candidate.startswith("@"):
            candidate = candidate[1:]
        elif (
            "/" in candidate
            or lowered.startswith(("http://", "https://", "www.", "tiktok.com", "m.tiktok.com"))
            or any(ch.isspace() for ch in candidate)
        ):
            return None
    candidate = _INVISIBLE_RE.sub("", candidate).strip().lower()
    if not _USERNAME_RE.match(candidate):
        return None
    if candidate.startswith(".") or candidate.endswith(".") or ".." in candidate:
        return None
    if not any(ch.isalnum() for ch in candidate):
        return None
    return candidate


def canonical_profile_url(username: str) -> str:
    """Canonical public profile URL derived from a normalised username."""
    return f"https://www.tiktok.com/@{username}"
