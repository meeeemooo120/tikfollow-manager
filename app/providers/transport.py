"""Minimal HTTP transport used by the official TikTok connector.

Only :class:`UrllibHttpTransport` performs real network I/O, and only when the
connector is configured and the user explicitly runs an action. Tests inject a
fake transport so no network access ever happens in the test-suite.

No request headers or bodies (which may contain tokens/secrets) are logged or
included in raised error messages.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol
from urllib import error as urlerror
from urllib import parse as urlparse
from urllib import request as urlrequest

_MAX_RESPONSE_BYTES = 2_000_000
_DEFAULT_TIMEOUT = 15.0


class TransportError(Exception):
    """Network failure with a stable code (never includes request secrets)."""

    def __init__(self, code: str = "network_error", message: str | None = None) -> None:
        self.code = code
        super().__init__(message or code)


@dataclass(frozen=True)
class HttpResponse:
    status: int
    body: Any = None
    headers: Mapping[str, str] = field(default_factory=dict)

    def header(self, name: str, default: str | None = None) -> str | None:
        lowered = name.lower()
        for key, value in self.headers.items():
            if str(key).lower() == lowered:
                return str(value)
        return default


class HttpTransport(Protocol):
    def request(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str] | None = None,
        data: Mapping[str, str] | bytes | None = None,
        json_body: Mapping[str, Any] | None = None,
        timeout: float = _DEFAULT_TIMEOUT,
    ) -> HttpResponse: ...


def _decode_body(raw: bytes, headers: Mapping[str, str]) -> Any:
    if not raw:
        return None
    text = raw.decode("utf-8", errors="replace")
    content_type = ""
    for key, value in headers.items():
        if str(key).lower() == "content-type":
            content_type = str(value).lower()
            break
    stripped = text.lstrip()
    if "json" in content_type or stripped[:1] in "{[":
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return text
    return text


class UrllibHttpTransport:
    """Standard-library HTTP transport (no third-party dependency)."""

    def request(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str] | None = None,
        data: Mapping[str, str] | bytes | None = None,
        json_body: Mapping[str, Any] | None = None,
        timeout: float = _DEFAULT_TIMEOUT,
    ) -> HttpResponse:
        request_headers = dict(headers or {})
        body: bytes | None = None
        if json_body is not None:
            body = json.dumps(json_body).encode("utf-8")
            request_headers.setdefault("Content-Type", "application/json")
        elif data is not None:
            if isinstance(data, Mapping):
                body = urlparse.urlencode([(str(k), str(v)) for k, v in data.items()]).encode("utf-8")
            else:
                body = bytes(data)
            request_headers.setdefault("Content-Type", "application/x-www-form-urlencoded")

        request = urlrequest.Request(
            url, data=body, headers=request_headers, method=method.upper()
        )
        try:
            with urlrequest.urlopen(request, timeout=timeout) as response:
                raw = response.read(_MAX_RESPONSE_BYTES)
                status = int(response.status)
                response_headers = {str(k): str(v) for k, v in response.headers.items()}
        except urlerror.HTTPError as exc:
            try:
                raw = exc.read(_MAX_RESPONSE_BYTES)
            except Exception:
                raw = b""
            status = int(exc.code)
            response_headers = (
                {str(k): str(v) for k, v in exc.headers.items()} if exc.headers else {}
            )
        except (urlerror.URLError, TimeoutError, OSError) as exc:
            # Deliberately generic: the URL query may contain the authorization code.
            raise TransportError("network_error", "Network request failed") from exc

        return HttpResponse(status=status, body=_decode_body(raw, response_headers), headers=response_headers)


__all__ = [
    "HttpResponse",
    "HttpTransport",
    "TransportError",
    "UrllibHttpTransport",
]
