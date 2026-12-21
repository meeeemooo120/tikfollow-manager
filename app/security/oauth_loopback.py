"""Loopback HTTP listener for the TikTok Login Kit desktop redirect.

The desktop OAuth flow redirects the system browser to a registered loopback
URI (``http://localhost:PORT/path`` or ``http://127.0.0.1:PORT/path`` — PRD /
TikTok desktop requirements). This listener binds **only** ``127.0.0.1`` on
that exact port/path, accepts a single authorization callback, replies with a
small HTML page and emits the received ``code`` / ``state`` / ``error``.

Request parsing is a pure function (:func:`parse_callback_request`) so it can
be unit-tested without sockets. The OAuth state is validated later by
:class:`~app.providers.official_connector.OfficialTikTokConnector`; this
listener never exchanges codes, touches tokens or logs query strings.
"""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import parse_qs, urlparse

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtNetwork import QHostAddress, QTcpServer, QTcpSocket

_MAX_REQUEST_BYTES = 32_768

_CALLBACK_HTML = """<!doctype html>
<html lang="ar" dir="rtl">
<head>
<meta charset="utf-8">
<title>TikFollow Manager</title>
<style>
body{font-family:"Segoe UI",Tahoma,Arial,sans-serif;background:#F4F6FB;color:#0F172A;
display:flex;align-items:center;justify-content:center;min-height:100vh;margin:0}
main{background:#fff;border:1px solid #E2E8F0;border-radius:16px;padding:32px 36px;
max-width:520px;box-shadow:0 8px 30px rgba(15,23,42,.06);line-height:1.8}
h1{font-size:20px;margin:0 0 8px;color:#0E9F8E}
p{margin:6px 0;color:#334155}
.ltr{direction:ltr;text-align:left;font-size:13px;color:#64748B;margin-top:14px}
</style>
</head>
<body>
<main>
<h1>تم استلام تسجيل الدخول</h1>
<p>يمكنك إغلاق هذه النافذة والعودة إلى تطبيق TikFollow Manager.</p>
<p class="ltr">Sign-in response received. You can close this window and return to TikFollow Manager.</p>
</main>
</body>
</html>
"""


@dataclass(frozen=True)
class CallbackResult:
    kind: str  # "callback" | "not_found" | "bad_request"
    code: str = ""
    state: str = ""
    error: str = ""


def parse_callback_request(raw_request: bytes | str, expected_path: str) -> CallbackResult:
    """Parse the HTTP request line/query without performing any side effects."""
    text = (
        raw_request.decode("latin-1", errors="replace")
        if isinstance(raw_request, (bytes, bytearray))
        else str(raw_request)
    )
    first_line = text.split("\r\n", 1)[0].split("\n", 1)[0].strip()
    parts = first_line.split(" ")
    if len(parts) < 2:
        return CallbackResult("bad_request")
    method, target = parts[0].upper(), parts[1]
    if method != "GET":
        return CallbackResult("bad_request")
    parsed = urlparse(target)
    expected = expected_path or "/"
    if parsed.path != expected:
        return CallbackResult("not_found")
    params = parse_qs(parsed.query, keep_blank_values=True)
    code = (params.get("code") or [""])[0]
    state = (params.get("state") or [""])[0]
    error = (params.get("error") or [""])[0]
    if not code and not error:
        return CallbackResult("bad_request", state=state)
    return CallbackResult("callback", code=code, state=state, error=error)


def _http_response(status_line: str, body: str, content_type: str) -> bytes:
    payload = body.encode("utf-8")
    headers = (
        f"HTTP/1.1 {status_line}\r\n"
        f"Content-Type: {content_type}\r\n"
        f"Content-Length: {len(payload)}\r\n"
        "Cache-Control: no-store\r\n"
        "Referrer-Policy: no-referrer\r\n"
        "Connection: close\r\n"
        "\r\n"
    ).encode("ascii")
    return headers + payload


class OAuthLoopbackServer(QObject):
    """Receives exactly one OAuth redirect on a loopback address."""

    #: (code, state, error) — empty strings when absent.
    callback_received = Signal(str, str, str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._server = QTcpServer(self)
        self._server.newConnection.connect(self._on_new_connection)
        self._expected_path = "/"
        self._buffers: dict[int, bytearray] = {}
        self._sockets: dict[int, QTcpSocket] = {}
        self._completed = False

    # ---------------------------------------------------------------- control
    def start(self, redirect_uri: str) -> bool:
        """Listen on 127.0.0.1:<port> for the given validated loopback URI."""
        parsed = urlparse(redirect_uri)
        if parsed.scheme != "http" or parsed.hostname not in ("localhost", "127.0.0.1"):
            raise ValueError("Loopback http redirect URI required")
        try:
            port = parsed.port
        except ValueError as exc:
            raise ValueError("Invalid port in redirect URI") from exc
        if port is None or not (1 <= port <= 65535):
            raise ValueError("Redirect URI must include an explicit port")
        if parsed.query or parsed.fragment:
            raise ValueError("Redirect URI must not contain query or fragment")
        self._expected_path = parsed.path or "/"
        self._completed = False
        return self._server.listen(QHostAddress("127.0.0.1"), port)

    def is_listening(self) -> bool:
        return self._server.isListening()

    def port(self) -> int:
        return int(self._server.serverPort())

    def stop(self, *, abort_pending: bool = True) -> None:
        """Stop listening. Pending sockets are aborted unless a reply is flushing."""
        self._server.close()
        if abort_pending:
            for socket in list(self._sockets.values()):
                try:
                    socket.abort()
                except Exception:
                    pass
            self._sockets.clear()
            self._buffers.clear()

    # --------------------------------------------------------------- sockets
    def _on_new_connection(self) -> None:
        while self._server.hasPendingConnections():
            socket = self._server.nextPendingConnection()
            key = id(socket)
            self._sockets[key] = socket
            self._buffers[key] = bytearray()
            socket.readyRead.connect(lambda k=key: self._on_ready_read(k))
            socket.disconnected.connect(lambda k=key: self._cleanup_socket(k))
            if socket.bytesAvailable() > 0:
                self._on_ready_read(key)

    def _cleanup_socket(self, key: int) -> None:
        socket = self._sockets.pop(key, None)
        self._buffers.pop(key, None)
        if socket is not None:
            socket.deleteLater()

    def _on_ready_read(self, key: int) -> None:
        socket = self._sockets.get(key)
        buffer = self._buffers.get(key)
        if socket is None or buffer is None:
            return
        chunk = bytes(socket.readAll())
        if chunk:
            if len(buffer) + len(chunk) > _MAX_REQUEST_BYTES:
                self._send(socket, "413 Payload Too Large", "Request too large", "text/plain; charset=utf-8")
                return
            buffer.extend(chunk)
        if b"\r\n\r\n" not in buffer and b"\n\n" not in buffer:
            return

        result = parse_callback_request(bytes(buffer), self._expected_path)
        if result.kind == "callback":
            self._send(socket, "200 OK", _CALLBACK_HTML, "text/html; charset=utf-8")
            if self._completed:
                return
            self._completed = True
            # Stop accepting new connections but let the reply flush first.
            self._server.close()
            code, state, error = result.code, result.state, result.error
            QTimer.singleShot(
                0, lambda c=code, s=state, e=error: self.callback_received.emit(c, s, e)
            )
        elif result.kind == "not_found":
            self._send(socket, "404 Not Found", "Not found", "text/plain; charset=utf-8")
        else:
            self._send(socket, "400 Bad Request", "Bad request", "text/plain; charset=utf-8")

    @staticmethod
    def _send(socket: QTcpSocket, status_line: str, body: str, content_type: str) -> None:
        try:
            socket.write(_http_response(status_line, body, content_type))
            socket.flush()
            socket.disconnectFromHost()
        except Exception:
            try:
                socket.abort()
            except Exception:
                pass


__all__ = ["CallbackResult", "OAuthLoopbackServer", "parse_callback_request"]
