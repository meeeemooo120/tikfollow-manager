"""Account type classification (Personal / Business / Unknown).

Classification is only as reliable as the available data:

* If the data source explicitly provides ``personal`` or ``business`` the
  result is marked ``is_estimate=False``.
* Otherwise commercial signal words in the display name / bio indicate a
  business account (estimate).
* Otherwise a non-empty bio without commercial signals indicates a personal
  account (estimate).
* With no usable text the type stays ``None`` (Unknown) instead of guessing.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.constants import AccountType

_EN_SIGNALS: tuple[str, ...] = (
    "official",
    "store",
    "shop",
    "company",
    "business",
    "brand",
    "agency",
    "whatsapp",
    "contact us",
    "order now",
    "book now",
    "for business inquiries",
    "dm for orders",
)

_AR_SIGNALS: tuple[str, ...] = (
    "متجر",
    "شركة",
    "مؤسسة",
    "للطلب",
    "للتواصل",
    "للاستفسار",
    "واتساب",
    "الحساب الرسمي",
    "للإعلان",
    "خدماتنا",
    "توصيل",
    "خصومات",
    "براند",
    "وكالة",
)

_EN_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (signal, re.compile(rf"\b{re.escape(signal)}\b", re.IGNORECASE)) for signal in _EN_SIGNALS
)


@dataclass(frozen=True)
class ClassificationResult:
    """``account_type``: ``personal`` / ``business`` / ``None`` (unknown)."""

    account_type: str | None
    is_estimate: bool
    matched_signals: tuple[str, ...] = ()


class AccountClassifier:
    def classify(
        self,
        display_name: str | None = None,
        bio: str | None = None,
        type_hint: str | None = None,
    ) -> ClassificationResult:
        hint = (type_hint or "").strip().lower()
        if hint in (AccountType.PERSONAL.value, AccountType.BUSINESS.value):
            return ClassificationResult(account_type=hint, is_estimate=False)

        parts = [part.strip() for part in (display_name, bio) if isinstance(part, str) and part.strip()]
        if not parts:
            return ClassificationResult(account_type=None, is_estimate=False)
        text = " ".join(parts)

        signals = self._business_signals(text)
        if signals:
            return ClassificationResult(
                account_type=AccountType.BUSINESS.value,
                is_estimate=True,
                matched_signals=signals,
            )
        if isinstance(bio, str) and len(bio.strip()) >= 3:
            return ClassificationResult(account_type=AccountType.PERSONAL.value, is_estimate=True)
        return ClassificationResult(account_type=None, is_estimate=False)

    @staticmethod
    def _business_signals(text: str) -> tuple[str, ...]:
        found: list[str] = []
        for signal, pattern in _EN_PATTERNS:
            if pattern.search(text):
                found.append(signal)
        for signal in _AR_SIGNALS:
            if signal in text:
                found.append(signal)
        return tuple(found)


__all__ = ["AccountClassifier", "ClassificationResult"]
