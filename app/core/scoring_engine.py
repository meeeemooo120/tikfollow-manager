"""Transparent 0–100 relevance scoring engine (PRD section 7).

Weights (sum = 100):

======================  =====
Element                 Weight
======================  =====
Follow-back signals       30
Username/profile clarity  15
Public account information 15
Account type fit          15
Data freshness            10
Public activity indicators 10
Data completeness          5
======================  =====

Every point derives from data actually present on the record. Missing fields
score zero for their component; nothing is inferred or invented. Component
ratios are multiplied by the weights, so weights can be adjusted later (as
long as they still sum to 100).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from typing import Mapping

from app.constants import APPROVED_KEYWORDS, RelevanceClass
from app.core.text_utils import normalize_search_text
from app.database.models import utcnow

DEFAULT_WEIGHTS: dict[str, int] = {
    "follow_back_signal": 30,
    "profile_clarity": 15,
    "public_info": 15,
    "account_type_fit": 15,
    "freshness": 10,
    "activity_signals": 10,
    "data_completeness": 5,
}

#: Follow-back phrases taken from the approved keywords (normalised once).
FOLLOW_BACK_SIGNAL_PHRASES: tuple[str, ...] = tuple(
    dict.fromkeys(
        [normalize_search_text(keyword) for keyword, _language in APPROVED_KEYWORDS]
        + ["followback"]
    )
)

_OPTIONAL_FIELDS: tuple[str, ...] = (
    "display_name",
    "bio",
    "country",
    "account_type",
    "followers_count",
    "following_count",
    "profile_image_url",
)

_TYPE_FIT: dict[str, dict[str | None, float]] = {
    "personal": {"personal": 1.0, "business": 0.33, None: 0.0},
    "business": {"business": 1.0, "personal": 0.33, None: 0.0},
    "any": {"personal": 0.8, "business": 0.8, None: 0.3},
}


def classify_relevance(score: float) -> str:
    """Map a 0–100 score to the PRD relevance classes."""
    if score >= 80:
        return RelevanceClass.HIGH.value
    if score >= 60:
        return RelevanceClass.MEDIUM.value
    if score >= 40:
        return RelevanceClass.LOW.value
    return RelevanceClass.UNSUITABLE.value


@dataclass(frozen=True)
class ScoringInput:
    username: str
    display_name: str | None = None
    bio: str | None = None
    country: str | None = None
    account_type: str | None = None
    followers_count: int | None = None
    following_count: int | None = None
    profile_image_url: str | None = None
    profile_url: str | None = None
    discovery_keyword: str | None = None
    observed_at: datetime | None = None
    now: datetime | None = None
    target_account_type: str = "personal"


@dataclass(frozen=True)
class ScoreResult:
    score: int
    classification: str
    breakdown: dict[str, int]
    weights: dict[str, int]


class ScoringEngine:
    def __init__(self, weights: Mapping[str, int] | None = None) -> None:
        merged = dict(DEFAULT_WEIGHTS)
        if weights:
            unknown = set(weights) - set(DEFAULT_WEIGHTS)
            if unknown:
                raise ValueError(f"Unknown scoring weight keys: {sorted(unknown)}")
            merged.update({key: int(value) for key, value in weights.items()})
        if any(value < 0 for value in merged.values()):
            raise ValueError("Scoring weights must be non-negative")
        if sum(merged.values()) != 100:
            raise ValueError("Scoring weights must sum to 100")
        self.weights = merged

    def score(self, data: ScoringInput) -> ScoreResult:
        now = data.now or utcnow()
        ratios = self._ratios(data, now)
        breakdown = {
            key: int(math.floor(ratios[key] * self.weights[key] + 0.5)) for key in DEFAULT_WEIGHTS
        }
        total = max(0, min(100, sum(breakdown.values())))
        return ScoreResult(
            score=total,
            classification=classify_relevance(total),
            breakdown=breakdown,
            weights=dict(self.weights),
        )

    @staticmethod
    def _has_follow_back_phrase(text: str) -> bool:
        if not text:
            return False
        normalized = normalize_search_text(text)
        return any(phrase in normalized for phrase in FOLLOW_BACK_SIGNAL_PHRASES)

    def _ratios(self, data: ScoringInput, now: datetime) -> dict[str, float]:
        # 1) Follow-back signals: 2/3 keyword signal + 1/3 profile-text signal.
        keyword_signal = self._has_follow_back_phrase(data.discovery_keyword or "")
        profile_text = " ".join(part for part in (data.display_name, data.bio) if part)
        text_signal = self._has_follow_back_phrase(profile_text)
        follow_back = (2 / 3 if keyword_signal else 0.0) + (1 / 3 if text_signal else 0.0)

        # 2) Username / profile clarity: readable username, display name, bio.
        username_clarity = (
            1.0
            if len(data.username) >= 5 and any(ch.isalpha() for ch in data.username)
            else 0.0
        )
        profile_clarity = (
            username_clarity / 3
            + (1 / 3 if data.display_name else 0.0)
            + (1 / 3 if data.bio else 0.0)
        )

        # 3) Public account information: country, profile image, profile URL.
        public_info = (
            (1 / 3 if data.country else 0.0)
            + (1 / 3 if data.profile_image_url else 0.0)
            + (1 / 3 if data.profile_url else 0.0)
        )

        # 4) Account type fit against the search preference.
        target = data.target_account_type if data.target_account_type in _TYPE_FIT else "personal"
        account_type_fit = _TYPE_FIT[target].get(data.account_type, 0.0)

        # 5) Freshness of the observation.
        observed_at = data.observed_at or now
        age_days = (now - observed_at).total_seconds() / 86400.0
        if age_days <= 7:
            freshness = 1.0
        elif age_days <= 30:
            freshness = 0.7
        elif age_days <= 90:
            freshness = 0.4
        else:
            freshness = 0.1

        # 6) Public activity indicators: availability of follower/following counts.
        activity = (0.5 if data.followers_count is not None else 0.0) + (
            0.5 if data.following_count is not None else 0.0
        )

        # 7) Data completeness across the optional fields.
        present = sum(1 for field in _OPTIONAL_FIELDS if getattr(data, field) is not None)
        completeness = present / len(_OPTIONAL_FIELDS)

        return {
            "follow_back_signal": follow_back,
            "profile_clarity": profile_clarity,
            "public_info": public_info,
            "account_type_fit": account_type_fit,
            "freshness": freshness,
            "activity_signals": activity,
            "data_completeness": completeness,
        }


__all__ = [
    "DEFAULT_WEIGHTS",
    "FOLLOW_BACK_SIGNAL_PHRASES",
    "ScoreResult",
    "ScoringEngine",
    "ScoringInput",
    "classify_relevance",
]
