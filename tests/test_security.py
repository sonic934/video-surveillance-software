import json
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from nvr.bootlog import redact_secrets
from nvr.events import allowed_snapshot_path
from nvr.remote import RemoteHub, RemoteServer
from nvr.update import allowed_update_url
from nvr.users import upsert_user


class FakeHub(RemoteHub):
    def channels(self) -> list[dict]:
        return [{"key": "cam:0", "name": "верх"}]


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


def test_redact_camera_password_in_rtsp_and_query():
    raw = "open rtsp://admin:camera-pass@10.0.0.8/live and /user=admin&password=camera-pass"
    hidden = redact_secrets(raw)
    assert "camera-pass" not in hidden
    assert "admin:<redacted>@" in hidden
    assert "password=<redacted>" in hidden


def test_update_url_allows_github_https_only():
    assert allowed_update_url("https://github.com/sonic934/video-surveillance-software/releases/download/v1/a.exe")
    assert allowed_update_url("https://objects.githubusercontent.com/github-production-release-asset/1")
    assert not allowed_update_url("http://github.com/sonic934/video-surveillance-software/releases/download/v1/a.exe")
    assert not allowed_update_url("https://example.test/OnvifNvr-Setup-1.2.0.exe")


def test_event_snapshot_stays_inside_app_data(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path / "AppData" / "Roaming"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    from nvr.paths import app_data_dir

    folder = app_data_dir() / "event-snaps"
    folder.mkdir(parents=True, exist_ok=True)
    good = folder / "shot.jpg"
    good.write_bytes(b"jpeg")
    outsider = tmp_path / "outside.jpg"
    outsider.write_bytes(b"jpeg")
    assert allowed_snapshot_path(good)
    assert not allowed_snapshot_path(outsider)
    assert not allowed_snapshot_path(folder / ".." / ".." / "outside.jpg")


def test_remote_requires_user_and_limits_login(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path / "AppData" / "Roaming"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    server = RemoteServer(FakeHub())
    server.start(18766, "pair-token")
    try:
        code, raw = _call(
            "http://127.0.0.1:18766/api/login",
            payload={"pair_token": "pair-token", "username": "admin", "password": "secret12"},
        )
        assert code == 403
        assert "пользователя" in json.loads(raw.decode("utf-8"))["error"]
        upsert_user("admin", "secret12", "admin")
        for _ in range(8):
            code, _ = _call(
                "http://127.0.0.1:18766/api/login",
                payload={"pair_token": "wrong-token", "username": "admin", "password": "secret12"},
            )
            assert code == 403
        code, raw = _call(
            "http://127.0.0.1:18766/api/login",
            payload={"pair_token": "pair-token", "username": "admin", "password": "secret12"},
        )
        assert code == 403
        assert "попыток" in json.loads(raw.decode("utf-8"))["error"]
    finally:
        server.stop()


def test_remote_hides_internal_errors(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path / "AppData" / "Roaming"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    upsert_user("admin", "secret12", "admin")
    server = RemoteServer(FakeHub())
    server.start(18767, "pair-token")
    try:
        code, raw = _call(
            "http://127.0.0.1:18767/api/login",
            payload={"pair_token": "pair-token", "username": "admin", "password": "secret12"},
        )
        assert code == 200
        token = json.loads(raw.decode("utf-8"))["token"]
        code, raw = _call(
            "http://127.0.0.1:18767/api/archive/play?channel=cam:0&start=bad&end=bad",
            token=token,
        )
        assert code == 400
        payload = json.loads(raw.decode("utf-8"))
        assert payload["error"] == "Ошибка запроса"
        assert "not-a-date" not in payload["error"]
    finally:
        server.stop()
