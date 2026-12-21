"""Tests for the OAuth loopback callback listener and request parser."""

from __future__ import annotations

import socket
import threading
import time
import urllib.error
import urllib.request

import pytest

from app.security.oauth_loopback import OAuthLoopbackServer, parse_callback_request


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _http_get(url: str, timeout: float = 5.0) -> tuple[int, str]:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            return int(response.status), response.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        return int(exc.code), exc.read().decode("utf-8", errors="replace")


def _wait_for(qapp, condition, timeout: float = 6.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        qapp.processEvents()
        if condition():
            return True
        time.sleep(0.01)
    qapp.processEvents()
    return bool(condition())


# -------------------------------------------------------------- pure parser
def test_parse_valid_callback_request_decodes_query():
    raw = (
        b"GET /callback?code=abc%2F123%3D&state=state-xyz&scopes=user.info.basic "
        b"HTTP/1.1\r\nHost: 127.0.0.1:51234\r\n\r\n"
    )
    result = parse_callback_request(raw, "/callback")
    assert result.kind == "callback"
    assert result.code == "abc/123="
    assert result.state == "state-xyz"
    assert result.error == ""


def test_parse_error_callback_and_edge_cases():
    denied = parse_callback_request("GET /cb?error=access_denied&state=s1 HTTP/1.1\r\n\r\n", "/cb")
    assert denied.kind == "callback" and denied.error == "access_denied" and denied.code == ""
    assert denied.state == "s1"

    assert parse_callback_request("GET /favicon.ico HTTP/1.1\r\n\r\n", "/callback").kind == "not_found"
    assert parse_callback_request("POST /callback?code=x&state=y HTTP/1.1\r\n\r\n", "/callback").kind == "bad_request"
    assert parse_callback_request("GET /callback?foo=bar HTTP/1.1\r\n\r\n", "/callback").kind == "bad_request"
    assert parse_callback_request("garbage", "/callback").kind == "bad_request"
    assert parse_callback_request(b"", "/callback").kind == "bad_request"


# ------------------------------------------------------------ real listener
def test_loopback_server_receives_callback_and_replies_with_html(qapp):
    port = _free_port()
    uri = f"http://127.0.0.1:{port}/callback"
    server = OAuthLoopbackServer()
    received: list[tuple[str, str, str]] = []
    server.callback_received.connect(lambda code, state, error: received.append((code, state, error)))

    assert server.start(uri) is True
    assert server.is_listening() is True and server.port() == port

    holder: dict[str, tuple[int, str]] = {}

    def browser() -> None:
        holder["response"] = _http_get(f"{uri}?code=code-123&state=state-xyz")

    thread = threading.Thread(target=browser)
    thread.start()
    assert _wait_for(qapp, lambda: bool(holder))
    thread.join(timeout=5)
    assert _wait_for(qapp, lambda: bool(received))
    qapp.processEvents()

    assert received == [("code-123", "state-xyz", "")]
    status, body = holder["response"]
    assert status == 200
    assert "تم استلام تسجيل الدخول" in body
    assert "TikFollow Manager" in body and "close this window" in body
    assert server.is_listening() is False  # listener closes after the first callback

    server.stop()
    server.deleteLater()
    qapp.processEvents()


def test_loopback_server_surfaces_denied_error_callback(qapp):
    port = _free_port()
    uri = f"http://127.0.0.1:{port}/callback"
    server = OAuthLoopbackServer()
    received: list[tuple[str, str, str]] = []
    server.callback_received.connect(lambda code, state, error: received.append((code, state, error)))
    assert server.start(uri) is True

    holder: dict[str, tuple[int, str]] = {}

    def browser() -> None:
        holder["response"] = _http_get(f"{uri}?error=access_denied&state=state-1")

    thread = threading.Thread(target=browser)
    thread.start()
    assert _wait_for(qapp, lambda: bool(holder) and bool(received))
    thread.join(timeout=5)

    assert received == [("", "state-1", "access_denied")]
    assert holder["response"][0] == 200
    assert server.is_listening() is False
    server.deleteLater()
    qapp.processEvents()


def test_loopback_server_ignores_other_paths_and_keeps_listening(qapp):
    port = _free_port()
    base = f"http://127.0.0.1:{port}"
    uri = f"{base}/callback"
    server = OAuthLoopbackServer()
    received: list[tuple[str, str, str]] = []
    server.callback_received.connect(lambda code, state, error: received.append((code, state, error)))
    assert server.start(uri) is True

    # A stray request to another path gets 404 and does not consume the flow.
    holder: dict[str, tuple[int, str]] = {}
    thread = threading.Thread(target=lambda: holder.setdefault("favicon", _http_get(f"{base}/favicon.ico")))
    thread.start()
    assert _wait_for(qapp, lambda: bool(holder))
    thread.join(timeout=5)
    assert holder["favicon"][0] == 404
    assert server.is_listening() is True and received == []

    # A malformed callback (no code/error) gets 400 and the listener stays up.
    holder.clear()
    thread = threading.Thread(target=lambda: holder.setdefault("bad", _http_get(f"{uri}?foo=bar")))
    thread.start()
    assert _wait_for(qapp, lambda: bool(holder))
    thread.join(timeout=5)
    assert holder["bad"][0] == 400
    assert server.is_listening() is True and received == []

    # The real callback is still accepted afterwards.
    holder.clear()
    thread = threading.Thread(target=lambda: holder.setdefault("good", _http_get(f"{uri}?code=ok&state=s2")))
    thread.start()
    assert _wait_for(qapp, lambda: bool(holder) and bool(received))
    thread.join(timeout=5)
    assert holder["good"][0] == 200
    assert received == [("ok", "s2", "")]
    assert server.is_listening() is False
    server.deleteLater()
    qapp.processEvents()


def test_loopback_server_stop_aborts_and_invalid_redirects_rejected(qapp):
    port = _free_port()
    server = OAuthLoopbackServer()
    for bad in (
        f"https://127.0.0.1:{port}/callback",
        f"http://example.com:{port}/callback",
        "http://localhost/callback",
        f"http://localhost:{port}/callback?x=1",
        "ftp://localhost:10/callback",
    ):
        with pytest.raises(ValueError):
            server.start(bad)
    assert server.is_listening() is False

    uri = f"http://127.0.0.1:{port}/callback"
    assert server.start(uri) is True
    server.stop()
    assert server.is_listening() is False
    # Nothing is listening anymore.
    with pytest.raises((urllib.error.URLError, ConnectionError, OSError)):
        _http_get(f"{uri}?code=x&state=y", timeout=1.0)
    server.deleteLater()
    qapp.processEvents()
