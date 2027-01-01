"""Локальный сервер для телефона: вход, живое видео, события, архив и PTZ."""

from __future__ import annotations

import json
import logging
import secrets
import socket
import tempfile
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from nvr.access import (
    PERM_ARCHIVE_EXPORT,
    PERM_ARCHIVE_VIEW,
    PERM_LIVE,
    PERM_PTZ,
    PERM_RECORD,
    ROLE_ADMIN,
    role_allows,
)
from nvr.users import authenticate, load_users

log = logging.getLogger(__name__)

SESSION_TTL = 12 * 3600
MAX_JSON_BODY = 64 * 1024
MAX_CLIP_SECONDS = 2 * 3600
MAX_MJPEG_STREAMS = 8
LOGIN_WINDOW_SECONDS = 10 * 60
LOGIN_MAX_FAILURES = 8


def lan_ip() -> str:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("8.8.8.8", 80))
        return sock.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        sock.close()


def new_pair_token() -> str:
    return secrets.token_urlsafe(18)


def pairing_payload(host: str, port: int, token: str) -> str:
    return f"onvifnvr://{host}:{port}?token={token}"


class RemoteHub:
    """То, что сервер может спросить у работающей программы."""

    def channels(self) -> list[dict]:
        return []

    def live_jpeg(self, channel_key: str) -> bytes | None:
        return None

    def archive_items(self, channel_key: str, date_key: str) -> list[dict]:
        return []

    def events(self, limit: int = 100) -> list[dict]:
        return []

    def event_jpeg(self, event_id: str) -> bytes | None:
        return None

    def set_recording(self, enabled: bool) -> None:
        raise RuntimeError("Запись недоступна")

    def recording_enabled(self) -> bool:
        return False

    def ptz(self, camera_id: str, action: str, pan: float, tilt: float, zoom: float) -> None:
        raise RuntimeError("PTZ недоступен")

    def export_clip(self, channel_key: str, start: datetime, end: datetime, dest: Path) -> None:
        raise RuntimeError("Экспорт недоступен")


class RemoteServer:
    def __init__(self, hub: RemoteHub) -> None:
        self.hub = hub
        self.pair_token = ""
        self.port = 8765
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._sessions: dict[str, tuple[str, str, float]] = {}
        self._lock = threading.Lock()
        self._login_failures: dict[str, list[float]] = {}
        self._mjpeg_streams = 0

    @property
    def running(self) -> bool:
        return self._httpd is not None

    def start(self, port: int, pair_token: str) -> None:
        self.stop()
        self.port = int(port)
        self.pair_token = pair_token
        handler = _handler_for(self)
        httpd = ThreadingHTTPServer(("0.0.0.0", self.port), handler)
        httpd.daemon_threads = True
        self._httpd = httpd
        self._thread = threading.Thread(target=httpd.serve_forever, name="remote-server", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        httpd = self._httpd
        self._httpd = None
        if httpd is not None:
            httpd.shutdown()
            httpd.server_close()
        self._thread = None

    def login(self, pair_token: str, username: str, password: str, client_ip: str = "") -> dict:
        self._check_login_rate(client_ip)
        try:
            if not self.pair_token or len(pair_token) != len(self.pair_token) or not secrets.compare_digest(pair_token, self.pair_token):
                raise PermissionError("Неверный код сопряжения")
            users = load_users()
            if not users:
                raise PermissionError("Сначала создайте пользователя в программе")
            user = authenticate(username, password)
            if user is None:
                raise PermissionError("Неверное имя или пароль")
            token = secrets.token_urlsafe(24)
            with self._lock:
                self._sessions[token] = (user.username, user.role, time.time() + SESSION_TTL)
            return {"token": token, "username": user.username, "role": user.role}
        except PermissionError:
            self._note_login_failure(client_ip)
            raise

    def _check_login_rate(self, client_ip: str) -> None:
        key = client_ip or "unknown"
        now = time.time()
        with self._lock:
            recent = [stamp for stamp in self._login_failures.get(key, []) if now - stamp < LOGIN_WINDOW_SECONDS]
            self._login_failures[key] = recent
            if len(recent) >= LOGIN_MAX_FAILURES:
                raise PermissionError("Слишком много попыток входа")

    def _note_login_failure(self, client_ip: str) -> None:
        key = client_ip or "unknown"
        with self._lock:
            self._login_failures.setdefault(key, []).append(time.time())

    def session(self, token: str) -> tuple[str, str] | None:
        with self._lock:
            item = self._sessions.get(token)
            if item is None:
                return None
            name, role, expires = item
            if expires < time.time():
                self._sessions.pop(token, None)
                return None
            return name, role


def _handler_for(server: RemoteServer) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args) -> None:
            log.debug("remote: " + fmt, *args)

        def do_GET(self) -> None:  # noqa: N802
            self._dispatch()

        def do_POST(self) -> None:  # noqa: N802
            self._dispatch()

        def _dispatch(self) -> None:
            parsed = urlparse(self.path)
            try:
                if parsed.path == "/api/login" and self.command == "POST":
                    body = self._json_body()
                    result = server.login(
                        str(body.get("pair_token") or ""),
                        str(body.get("username") or ""),
                        str(body.get("password") or ""),
                        client_ip=self.client_address[0] if self.client_address else "",
                    )
                    self._json(200, result)
                    return
                role = self._role(parsed)
                if role is None:
                    self._json(401, {"error": "Нужен вход"})
                    return
                query = parse_qs(parsed.query)
                if parsed.path == "/api/channels":
                    self._require(role, PERM_LIVE)
                    self._json(200, {"channels": server.hub.channels(), "recording": server.hub.recording_enabled()})
                    return
                if parsed.path.startswith("/api/live/") and parsed.path.endswith(".jpg"):
                    self._require(role, PERM_LIVE)
                    key = parsed.path[len("/api/live/") : -4]
                    data = server.hub.live_jpeg(key)
                    if not data:
                        self._json(404, {"error": "Нет кадра"})
                        return
                    self._bytes(200, data, "image/jpeg")
                    return
                if parsed.path.startswith("/api/live/") and parsed.path.endswith(".mjpg"):
                    self._require(role, PERM_LIVE)
                    key = parsed.path[len("/api/live/") : -5]
                    self._mjpeg(key)
                    return
                if parsed.path == "/api/archive":
                    self._require(role, PERM_ARCHIVE_VIEW)
                    channel = (query.get("channel") or [""])[0]
                    date_key = (query.get("date") or [""])[0]
                    self._json(200, {"items": server.hub.archive_items(channel, date_key)})
                    return
                if parsed.path == "/api/archive/play":
                    self._require(role, PERM_ARCHIVE_VIEW)
                    self._send_clip(query)
                    return
                if parsed.path == "/api/events":
                    self._require(role, PERM_ARCHIVE_VIEW)
                    self._json(200, {"events": server.hub.events()})
                    return
                if parsed.path.startswith("/api/events/") and parsed.path.endswith(".jpg"):
                    self._require(role, PERM_ARCHIVE_VIEW)
                    event_id = parsed.path[len("/api/events/") : -4]
                    data = server.hub.event_jpeg(event_id)
                    if not data:
                        self._json(404, {"error": "Нет снимка"})
                        return
                    self._bytes(200, data, "image/jpeg")
                    return
                if parsed.path == "/api/record" and self.command == "POST":
                    self._require(role, PERM_RECORD)
                    body = self._json_body()
                    server.hub.set_recording(bool(body.get("enabled")))
                    self._json(200, {"recording": server.hub.recording_enabled()})
                    return
                if parsed.path == "/api/ptz" and self.command == "POST":
                    self._require(role, PERM_PTZ)
                    body = self._json_body()
                    server.hub.ptz(
                        str(body.get("camera_id") or ""),
                        str(body.get("action") or "stop"),
                        float(body.get("pan") or 0),
                        float(body.get("tilt") or 0),
                        float(body.get("zoom") or 0),
                    )
                    self._json(200, {"ok": True})
                    return
                if parsed.path == "/api/clip":
                    self._require(role, PERM_ARCHIVE_EXPORT)
                    self._send_clip(query)
                    return
                self._json(404, {"error": "Нет такого запроса"})
            except PermissionError as exc:
                self._json(403, {"error": str(exc)})
            except Exception:
                log.exception("Ошибка сервера телефона")
                self._json(400, {"error": "Ошибка запроса"})

        def _role(self, parsed) -> str | None:
            header = self.headers.get("Authorization") or ""
            token = header[7:].strip() if header.lower().startswith("bearer ") else ""
            if not token:
                token = (parse_qs(parsed.query).get("token") or [""])[0]
            session = server.session(token)
            if session is None:
                return None
            return session[1]

        def _send_clip(self, query: dict) -> None:
            channel = (query.get("channel") or [""])[0]
            start = datetime.fromisoformat((query.get("start") or [""])[0])
            end = datetime.fromisoformat((query.get("end") or [""])[0])
            if end <= start or (end - start).total_seconds() > MAX_CLIP_SECONDS:
                raise ValueError("Слишком длинный интервал")
            with tempfile.TemporaryDirectory() as tmp:
                dest = Path(tmp) / "clip.mp4"
                server.hub.export_clip(channel, start, end, dest)
                data = dest.read_bytes()
            self._bytes(200, data, "video/mp4")

        def _mjpeg(self, channel_key: str) -> None:
            with server._lock:
                if server._mjpeg_streams >= MAX_MJPEG_STREAMS:
                    self._json(429, {"error": "Слишком много потоков"})
                    return
                server._mjpeg_streams += 1
            self.send_response(200)
            self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            try:
                while True:
                    data = server.hub.live_jpeg(channel_key)
                    if data:
                        header = (
                            b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
                            + str(len(data)).encode("ascii")
                            + b"\r\n\r\n"
                        )
                        self.wfile.write(header)
                        self.wfile.write(data)
                        self.wfile.write(b"\r\n")
                        self.wfile.flush()
                    time.sleep(0.12)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                return
            finally:
                with server._lock:
                    server._mjpeg_streams = max(0, server._mjpeg_streams - 1)

        def _require(self, role: str, permission: str) -> None:
            if not role_allows(role, permission):
                raise PermissionError("Недостаточно прав")

        def _json_body(self) -> dict:
            length = int(self.headers.get("Content-Length") or 0)
            if length < 0 or length > MAX_JSON_BODY:
                raise ValueError("Слишком большой запрос")
            raw = self.rfile.read(length) if length else b"{}"
            data = json.loads(raw.decode("utf-8") or "{}")
            return data if isinstance(data, dict) else {}

        def _json(self, code: int, payload: dict) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self._bytes(code, raw, "application/json; charset=utf-8")

        def _bytes(self, code: int, data: bytes, content_type: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

    return Handler
