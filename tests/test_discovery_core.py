"""Unit tests for discovery core: normalisation, duplicates, classifier, scoring."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from app.core.account_classifier import AccountClassifier
from app.core.duplicate_detector import DuplicateDetector
from app.core.scoring_engine import (
    DEFAULT_WEIGHTS,
    ScoringEngine,
    ScoringInput,
    classify_relevance,
)
from app.core.text_utils import canonical_profile_url, normalize_search_text, normalize_username

NOW = datetime(2026, 12, 21, 12, 0, 0)


# ----------------------------------------------------------- username / text
@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Alice.FB", "alice.fb"),
        ("@Alice.FB", "alice.fb"),
        ("  @user_123  ", "user_123"),
        ("https://www.tiktok.com/@Alice.FB?lang=en", "alice.fb"),
        ("https://www.tiktok.com/@alice.fb/video/123", "alice.fb"),
        ("https://m.tiktok.com/@alice.fb", "alice.fb"),
        ("tiktok.com/@alice.fb/", "alice.fb"),
        ("user.name", "user.name"),
        ("\u200b@ghost\u200b", "ghost"),
        ("ab", "ab"),
        ("a" * 24, "a" * 24),
    ],
)
def test_normalize_username_accepts_and_normalizes(raw, expected):
    assert normalize_username(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [
        None,
        "",
        "   ",
        "a",  # too short
        "a" * 25,  # too long
        ".alice",
        "alice.",
        "alice..b",
        "alice bob",
        "https://example.com/@alice",
        "https://www.tiktok.com/",
        "tiktok.com/@",
        "___",
        "....",
        "@",
        "alice/bob",
        "ali$ce",
        "@@alice",
        12345,
    ],
)
def test_normalize_username_rejects_invalid_values(raw):
    assert normalize_username(raw) is None


def test_canonical_profile_url_is_derived_from_username():
    assert canonical_profile_url("alice.fb") == "https://www.tiktok.com/@alice.fb"


def test_normalize_search_text_folds_case_spacing_and_arabic_variants():
    assert normalize_search_text("  Follow   BACK ") == "follow back"
    assert normalize_search_text("Ｆ４Ｆ") == "f4f"  # NFKC full-width
    assert normalize_search_text("فُولُو   بَاك") == normalize_search_text("فولو باك")
    assert normalize_search_text("فــولو باك") == normalize_search_text("فولو باك")  # tatweel
    assert normalize_search_text("متابعة") == normalize_search_text("متابعه")
    assert normalize_search_text("أحمد") == normalize_search_text("احمد") == normalize_search_text("إحمد")
    assert normalize_search_text(None) == ""
    assert normalize_search_text("") == ""


def test_duplicate_detector_tracks_normalized_usernames():
    detector = DuplicateDetector()
    assert detector.is_duplicate("alice") is False
    detector.mark("alice")
    assert detector.is_duplicate("alice") is True
    assert detector.is_duplicate("bob") is False
    assert len(detector) == 1
    detector.clear()
    assert detector.is_duplicate("alice") is False
    assert len(detector) == 0


# ----------------------------------------------------------------- classifier
def test_classifier_uses_source_hint_as_reliable():
    classifier = AccountClassifier()
    personal = classifier.classify("Shop Owner", "Official store", type_hint="personal")
    assert personal.account_type == "personal"
    assert personal.is_estimate is False
    business = classifier.classify("Just me", "coffee lover", type_hint="business")
    assert business.account_type == "business"
    assert business.is_estimate is False
    # Unknown hints are ignored and text heuristics apply instead.
    ignored = classifier.classify("Shop Owner", "Official store", type_hint="robot")
    assert ignored.account_type == "business" and ignored.is_estimate is True


def test_classifier_estimates_business_from_english_and_arabic_signals():
    classifier = AccountClassifier()
    english = classifier.classify("Bob Store", "Best prices")
    assert english.account_type == "business" and english.is_estimate is True
    assert "store" in english.matched_signals

    arabic = classifier.classify("متجر ملابس", "للطلب واتساب")
    assert arabic.account_type == "business" and arabic.is_estimate is True
    assert "متجر" in arabic.matched_signals and "واتساب" in arabic.matched_signals

    agency = classifier.classify(None, "وكالة تسويق رقمي")
    assert agency.account_type == "business"


def test_classifier_estimates_personal_only_with_enough_text():
    classifier = AccountClassifier()
    personal = classifier.classify("سارة", "أحب القهوة والسفر")
    assert personal.account_type == "personal" and personal.is_estimate is True
    assert personal.matched_signals == ()

    english_personal = classifier.classify("Sarah", "coffee lover")
    assert english_personal.account_type == "personal"

    # Only a display name (no bio, no business signal) is not enough to guess.
    unknown = classifier.classify("Sarah", None)
    assert unknown.account_type is None and unknown.is_estimate is False
    empty = classifier.classify(None, None)
    assert empty.account_type is None

    # "workshop" contains "shop" but must not trigger the business signal.
    workshop = classifier.classify("My Workshop", "I fix bikes")
    assert workshop.account_type == "personal"
    assert workshop.matched_signals == ()


# -------------------------------------------------------------------- scoring
def _rich_input(**overrides) -> ScoringInput:
    values = dict(
        username="alice.fb",
        display_name="Alice",
        bio="Follow Back 💙",
        country="SA",
        account_type="personal",
        followers_count=1200,
        following_count=300,
        profile_image_url="https://img.example/a.jpg",
        profile_url="https://www.tiktok.com/@alice.fb",
        discovery_keyword="Follow Back",
        observed_at=NOW,
        now=NOW,
        target_account_type="personal",
    )
    values.update(overrides)
    return ScoringInput(**values)


def test_default_weights_sum_to_100_and_match_prd():
    assert sum(DEFAULT_WEIGHTS.values()) == 100
    assert DEFAULT_WEIGHTS == {
        "follow_back_signal": 30,
        "profile_clarity": 15,
        "public_info": 15,
        "account_type_fit": 15,
        "freshness": 10,
        "activity_signals": 10,
        "data_completeness": 5,
    }


def test_weight_validation():
    with pytest.raises(ValueError):
        ScoringEngine({"follow_back_signal": 50})  # sum != 100
    with pytest.raises(ValueError):
        ScoringEngine({"unknown_component": 0})
    with pytest.raises(ValueError):
        ScoringEngine({"follow_back_signal": -10, "freshness": 50})  # negative and wrong sum


def test_fully_complete_personal_account_scores_100_high():
    engine = ScoringEngine()
    result = engine.score(_rich_input())
    assert result.score == 100
    assert result.classification == "high"
    assert result.breakdown == DEFAULT_WEIGHTS
    assert result.weights == DEFAULT_WEIGHTS


def test_scores_use_only_available_data_and_never_invent_fields():
    engine = ScoringEngine()
    # Valid readable username only: no profile URL, no bio, no counts, non-signal keyword.
    result = engine.score(
        ScoringInput(username="dave1", discovery_keyword="coffee", observed_at=NOW, now=NOW)
    )
    assert result.breakdown == {
        "follow_back_signal": 0,
        "profile_clarity": 5,  # username clarity only (1/3 of 15)
        "public_info": 0,
        "account_type_fit": 0,  # unknown type scores zero
        "freshness": 10,
        "activity_signals": 0,
        "data_completeness": 0,
    }
    assert result.score == 15
    assert result.classification == "unsuitable"


def test_follow_back_signal_points_come_from_keyword_and_text_signals():
    engine = ScoringEngine()
    keyword_only = engine.score(_rich_input(bio="coffee lover", display_name="Alice"))
    assert keyword_only.breakdown["follow_back_signal"] == 20  # 2/3 of 30
    text_only = engine.score(
        _rich_input(discovery_keyword="coffee lover", bio="I follow back always", display_name="Alice")
    )
    assert text_only.breakdown["follow_back_signal"] == 10  # 1/3 of 30
    both = engine.score(_rich_input())
    assert both.breakdown["follow_back_signal"] == 30
    arabic = engine.score(_rich_input(discovery_keyword="فولو باك", bio="فولو باك"))
    assert arabic.breakdown["follow_back_signal"] == 30
    neither = engine.score(_rich_input(discovery_keyword="coffee", bio="coffee lover"))
    assert neither.breakdown["follow_back_signal"] == 0


def test_profile_clarity_and_public_info_components():
    engine = ScoringEngine()
    short_username = engine.score(
        ScoringInput(username="ab", display_name="A", bio="hi there", observed_at=NOW, now=NOW)
    )
    assert short_username.breakdown["profile_clarity"] == 10  # display_name + bio, no username points

    with_url = engine.score(
        ScoringInput(
            username="ab",
            profile_url="https://www.tiktok.com/@ab",
            observed_at=NOW,
            now=NOW,
        )
    )
    assert with_url.breakdown["public_info"] == 5  # only profile URL of the three sub-signals

    full = engine.score(
        ScoringInput(
            username="abcde",
            display_name="A",
            bio="hi there",
            country="SA",
            profile_image_url="https://img/x.jpg",
            profile_url="https://www.tiktok.com/@abcde",
            observed_at=NOW,
            now=NOW,
        )
    )
    assert full.breakdown["profile_clarity"] == 15
    assert full.breakdown["public_info"] == 15


def test_account_type_fit_depends_on_target_preference():
    engine = ScoringEngine()
    personal_for_personal = engine.score(_rich_input(account_type="personal", target_account_type="personal"))
    business_for_personal = engine.score(_rich_input(account_type="business", target_account_type="personal"))
    business_for_business = engine.score(_rich_input(account_type="business", target_account_type="business"))
    unknown_for_personal = engine.score(_rich_input(account_type=None, target_account_type="personal"))
    unknown_for_any = engine.score(_rich_input(account_type=None, target_account_type="any"))

    assert personal_for_personal.breakdown["account_type_fit"] == 15
    assert business_for_personal.breakdown["account_type_fit"] == 5
    assert business_for_business.breakdown["account_type_fit"] == 15
    assert unknown_for_personal.breakdown["account_type_fit"] == 0
    assert unknown_for_any.breakdown["account_type_fit"] == 5
    assert business_for_personal.score == personal_for_personal.score - 10


def test_freshness_bands_use_observed_at():
    engine = ScoringEngine()

    def freshness(days_ago: float) -> int:
        result = engine.score(
            ScoringInput(
                username="abcde",
                observed_at=NOW - timedelta(days=days_ago),
                now=NOW,
            )
        )
        return result.breakdown["freshness"]

    assert freshness(0) == 10
    assert freshness(7) == 10
    assert freshness(8) == 7
    assert freshness(30) == 7
    assert freshness(31) == 4
    assert freshness(90) == 4
    assert freshness(91) == 1
    # Missing observed_at falls back to "now" (fresh data just observed).
    missing = engine.score(ScoringInput(username="abcde", observed_at=None, now=NOW))
    assert missing.breakdown["freshness"] == 10


def test_activity_indicators_and_completeness():
    engine = ScoringEngine()
    followers_only = engine.score(
        ScoringInput(username="abcde", followers_count=0, observed_at=NOW, now=NOW)
    )
    assert followers_only.breakdown["activity_signals"] == 5  # available even when count is zero
    assert followers_only.breakdown["data_completeness"] == 1  # 1 of 7 optional fields

    both = engine.score(
        ScoringInput(
            username="abcde",
            followers_count=10,
            following_count=20,
            display_name="A",
            bio="hello",
            observed_at=NOW,
            now=NOW,
        )
    )
    assert both.breakdown["activity_signals"] == 10
    assert both.breakdown["data_completeness"] == 3  # 4 of 7 → round(2.857) = 3


def test_custom_weights_are_respected():
    weights = dict(DEFAULT_WEIGHTS)
    weights["follow_back_signal"] = 10
    weights["freshness"] = 30
    engine = ScoringEngine(weights)
    result = engine.score(_rich_input())
    assert result.breakdown["follow_back_signal"] == 10
    assert result.breakdown["freshness"] == 30
    assert result.score == 100
    assert result.weights["freshness"] == 30


@pytest.mark.parametrize(
    ("score", "expected"),
    [
        (100, "high"),
        (80, "high"),
        (79.9, "medium"),
        (60, "medium"),
        (59.9, "low"),
        (40, "low"),
        (39.9, "unsuitable"),
        (0, "unsuitable"),
    ],
)
def test_relevance_thresholds(score, expected):
    assert classify_relevance(score) == expected
