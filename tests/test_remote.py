import json
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from nvr.remote import RemoteHub, RemoteServer, pairing_payload
from nvr.users import upsert_user


class FakeHub(RemoteHub):
    def channels(self) -> list[dict]:
        return [{"key": "cam:0", "name": "верх"}]

    def live_jpeg(self, channel_key: str) -> bytes | None:
        return b"\xff\xd8jpeg-bytes\xff\xd9" if channel_key == "cam:0" else None

    def archive_items(self, channel_key: str, date_key: str) -> list[dict]:
        if channel_key != "cam:0":
            return []
        return [{"channel": channel_key, "started_at": f"{date_key}T10:00:00", "ended_at": f"{date_key}T10:10:00", "kind": "motion"}]

    def recording_enabled(self) -> bool:
        return True


def _call(url: str, token: str = "", payload: dict | None = None) -> tuple[int, bytes]:
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    request = Request(url, data=data, method="POST" if payload is not None else "GET")
    if payload is not None:
        request.add_header("Content-Type", "application/json")
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    try:
        with urlopen(request, timeout=5) as response:
            return response.status, response.read()
    except HTTPError as exc:
        return exc.code, exc.read()


def test_pairing_payload():
    assert pairing_payload("192.168.1.8", 8765, "abc") == "onvifnvr://192.168.1.8:8765?token=abc"


def test_remote_login_and_live_frame(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path / "AppData" / "Roaming"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    upsert_user("admin", "secret12", "admin")
    server = RemoteServer(FakeHub())
    server.start(18765, "pair-token")
    try:
        code, _ = _call("http://127.0.0.1:18765/api/channels")
        assert code == 401
        code, raw = _call(
            "http://127.0.0.1:18765/api/login",
            payload={"pair_token": "pair-token", "username": "admin", "password": "secret12"},
        )
        assert code == 200
        token = json.loads(raw.decode("utf-8"))["token"]
        code, raw = _call("http://127.0.0.1:18765/api/channels", token=token)
        assert code == 200
        assert json.loads(raw.decode("utf-8"))["channels"][0]["key"] == "cam:0"
        code, raw = _call("http://127.0.0.1:18765/api/live/cam:0.jpg", token=token)
        assert code == 200
        assert raw.startswith(b"\xff\xd8")
        code, raw = _call("http://127.0.0.1:18765/api/archive?channel=cam:0&date=2026-12-29", token=token)
        assert code == 200
        assert json.loads(raw.decode("utf-8"))["items"][0]["kind"] == "motion"
        request = Request(f"http://127.0.0.1:18765/api/live/cam:0.mjpg?token={token}")
        with urlopen(request, timeout=5) as response:
            chunk = response.read(80)
        assert b"multipart/x-mixed-replace" in response.headers.get("Content-Type", "").encode() or b"--frame" in chunk
        assert b"--frame" in chunk
        code, _ = _call(
            "http://127.0.0.1:18765/api/login",
            payload={"pair_token": "wrong", "username": "admin", "password": "secret12"},
        )
        assert code == 403
    finally:
        server.stop()
