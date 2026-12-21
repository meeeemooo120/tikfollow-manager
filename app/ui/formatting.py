"""Display formatting helpers shared by the UI pages."""

from __future__ import annotations

from datetime import datetime, timezone

from app.core.i18n import Translator

NONE_MARK = "—"
_LRM = "\u200e"  # left-to-right mark


def ltr_text(text: str) -> str:
    """Anchor neutral punctuation (``@``, URL separators) left-to-right in RTL layouts."""
    if not text or text == NONE_MARK:
        return text
    return f"{_LRM}{text}"

_STATUS_VARIANTS: dict[str, str] = {
    "queued": "neutral",
    "awaiting_authorized_provider": "info",
    "processing": "warning",
    "succeeded": "success",
    "failed": "danger",
    "cancelled": "neutral",
    "unsupported": "purple",
}

_AUTH_VARIANTS: dict[str, str] = {
    "authorized": "success",
    "pending": "warning",
    "unverified": "neutral",
    "not_authorized": "danger",
}

_CLASSIFICATION_VARIANTS: dict[str, str] = {
    "high": "success",
    "medium": "info",
    "low": "warning",
    "unsuitable": "danger",
}


def format_datetime(value: datetime | None) -> str:
    """Format a stored naive-UTC datetime in the user's local time."""
    if value is None:
        return NONE_MARK
    aware = value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value
    return aware.astimezone().strftime("%Y-%m-%d %H:%M")


def format_score(score: float | None) -> str:
    if score is None:
        return NONE_MARK
    if float(score).is_integer():
        return str(int(score))
    return f"{score:.1f}"


def or_placeholder(value: str | None) -> str:
    if value is None or not str(value).strip():
        return NONE_MARK
    return str(value)


def status_variant(status: str) -> str:
    return _STATUS_VARIANTS.get(status, "neutral")


def auth_variant(authorization_status: str) -> str:
    return _AUTH_VARIANTS.get(authorization_status, "neutral")


def status_badge_text(translator: Translator, status: str) -> str:
    """Compact status label for table badges (full label stays in tooltips/filters)."""
    key = f"status_short.{status}"
    text = translator.tr(key)
    if text != key:
        return text
    fallback = f"status.{status}"
    text = translator.tr(fallback)
    return text if text != fallback else status


def classification_variant(classification: str | None) -> str:
    return _CLASSIFICATION_VARIANTS.get(classification or "", "neutral")


def format_count(value: int | None) -> str:
    if value is None:
        return NONE_MARK
    return f"{value:,}"


def source_display_name(translator: Translator, source_name: str | None) -> str:
    if not source_name:
        return translator.tr("source.unknown")
    key = f"source.{source_name}"
    label = translator.tr(key)
    return label if label != key else source_name


def source_type_label(translator: Translator, source_type: str | None) -> str:
    if not source_type:
        return NONE_MARK
    key = f"source_type.{source_type}"
    label = translator.tr(key)
    return label if label != key else source_type


def connector_error_text(translator: Translator, code: str) -> str:
    key = f"connector_error.{code}"
    text = translator.tr(key)
    return text if text != key else translator.tr("connector_error.unexpected")


def backup_error_text(translator: Translator, code: str) -> str:
    key = f"backup_error.{code}"
    text = translator.tr(key)
    return text if text != key else translator.tr("backup_error.backup_failed")


def export_error_text(translator: Translator, code: str) -> str:
    key = f"export_error.{code}"
    text = translator.tr(key)
    return text if text != key else translator.tr("export_error.export_failed")


def localize_reason(translator: Translator, value: str | None) -> str:
    """Translate a stored ``reason.*`` code; custom user text is shown as entered."""
    if not value:
        return NONE_MARK
    if value.startswith("reason."):
        text = translator.tr(value)
        return text if text != value else value
    return value


def localize_message(translator: Translator, value: str | None) -> str:
    """Translate a known operation message code; unknown raw text is kept."""
    if not value:
        return NONE_MARK
    key = f"message.{value}"
    text = translator.tr(key)
    return text if text != key else value


def operation_status_reason(
    translator: Translator,
    status: str,
    *,
    result_message: str | None = None,
    error_message: str | None = None,
) -> str:
    if error_message:
        return localize_message(translator, error_message)
    if result_message:
        return localize_message(translator, result_message)
    key = f"reason.{status}"
    text = translator.tr(key)
    return text if text != key else status


def operation_error_text(translator: Translator, code: str) -> str:
    key = f"operation_error.{code}"
    text = translator.tr(key)
    return text if text != key else translator.tr("operation_error.unexpected")


def localize_log_event(translator: Translator, event_type: str) -> str:
    key = f"log.event.{event_type}"
    text = translator.tr(key)
    return text if text != key else event_type


def localize_log_detail(translator: Translator, details: str | None) -> str:
    if not details:
        return NONE_MARK
    if details.startswith("retry_of:"):
        raw_id = details.split(":", 1)[1]
        return translator.tr("log.detail.retry_of", id=raw_id)
    key = f"log.detail.{details}"
    text = translator.tr(key)
    return text if text != key else details


def provider_error_text(translator: Translator, error_token: str) -> str:
    """Translate a stored ``<provider>:<code>`` error token for display."""
    code = error_token.split(":", 1)[1] if ":" in error_token else error_token
    key = f"provider_error.{code}"
    text = translator.tr(key)
    return text if text != key else error_token


def account_type_label(translator: Translator, account_type: str | None) -> str:
    value = account_type or "unknown"
    return translator.tr(f"option.account_type.{value}")


def search_languages_label(translator: Translator, languages: tuple[str, ...]) -> str:
    if set(languages) == {"ar", "en"}:
        return translator.tr("option.language.both")
    return "، ".join(translator.tr(f"option.language.{code}") for code in languages) if translator.is_rtl else ", ".join(
        translator.tr(f"option.language.{code}") for code in languages
    )
