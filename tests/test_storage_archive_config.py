import os
import time
from pathlib import Path

from nvr.archive.catalog import list_dates, list_recordings
from nvr.config import load_settings, save_settings
from nvr.credentials import decrypt_secret, encrypt_secret, is_encrypted
from nvr.models import SPLIT_TOP_BOTTOM, AppSettings, Camera
from nvr.recorder.ffmpeg import build_record_command
from nvr.recorder.storage import cleanup_storage


def test_password_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    secret = encrypt_secret("camera-pass")
    assert is_encrypted(secret)
    assert "camera-pass" not in secret
    assert decrypt_secret(secret) == "camera-pass"


def test_user_data_stays_out_of_bundle_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "AppData" / "Roaming"))
    from nvr.paths import app_data_dir, default_storage_dir, log_file

    data = app_data_dir()
    assert data.name in {"onvif-nvr", "OnvifNvr"}
    assert tmp_path in data.parents
    assert log_file() == data / "logs" / "app.log"
    assert default_storage_dir().name in {"onvif-nvr", "OnvifNvr"}
    bundle = tmp_path / "mei-extract"
    bundle.mkdir()
    assert bundle not in data.parents and data != bundle


def test_fresh_settings_have_no_cameras(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    loaded = load_settings(tmp_path / "missing-settings.json")
    assert loaded.cameras == []


def test_settings_persist_split_and_encrypted_password(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    path = tmp_path / "settings.json"
    settings = AppSettings()
    camera = Camera(name="Двор", host="10.0.0.5", password="hidden", split_mode=SPLIT_TOP_BOTTOM)
    settings.cameras.append(camera)
    settings.layout = 9
    save_settings(settings, path)
    raw = path.read_text(encoding="utf-8")
    assert "hidden" not in raw
    loaded = load_settings(path)
    assert loaded.layout == 9
    assert loaded.cameras[0].password == "hidden"
    assert loaded.cameras[0].split_mode == SPLIT_TOP_BOTTOM
    assert len(loaded.cameras[0].channels()) == 2


def test_cleanup_retention(tmp_path):
    old = tmp_path / "cam" / "2020-01-01"
    old.mkdir(parents=True)
    stale = old / "cam_20200101_000000.mkv"
    stale.write_bytes(b"old")
    os.utime(stale, (time.time() - 40 * 86400, time.time() - 40 * 86400))
    fresh_dir = tmp_path / "cam" / "2099-01-01"
    fresh_dir.mkdir(parents=True)
    fresh = fresh_dir / "cam_20990101_000000.mkv"
    fresh.write_bytes(b"new")
    deleted = cleanup_storage(tmp_path, retention_days=14, min_free_gb=0)
    assert stale in deleted or not stale.exists()
    assert fresh.exists()


def test_archive_catalog(tmp_path):
    folder = tmp_path / "Dvor_abc123" / "2026-12-29"
    folder.mkdir(parents=True)
    rec = folder / "abc123_20261229_101500.mkv"
    rec.write_bytes(b"video")
    items = list_recordings(tmp_path, camera_id="abc123", date_key="2026-12-29")
    assert len(items) == 1
    assert items[0].started_at.hour == 10
    assert "2026-12-29" in list_dates(tmp_path, camera_id="abc123")


def test_record_command_copy():
    cmd = build_record_command("ffmpeg", "rtsp://cam/stream", "out_%Y%m%d_%H%M%S.mkv", 600, "mkv")
    assert "-c" in cmd and "copy" in cmd
    assert "segment" in cmd
    assert "-rtsp_transport" in cmd
    assert cmd[-1].endswith(".mkv")
    file_cmd = build_record_command("ffmpeg", "/tmp/demo.mp4", "out_%Y%m%d_%H%M%S.mkv", 600, "mkv")
    assert "-rtsp_transport" not in file_cmd
    assert "-stream_loop" in file_cmd
