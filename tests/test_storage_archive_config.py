import os
import time
from pathlib import Path

from nvr.archive.catalog import list_dates, list_recordings
from nvr.config import load_settings, save_settings
from nvr.credentials import decrypt_secret, encrypt_secret, is_encrypted
from nvr.models import SPLIT_TOP_BOTTOM, AppSettings, Camera
from nvr.recorder.ffmpeg import build_record_command
from nvr.recorder.storage import archive_usage_bytes, cleanup_storage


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


def _aged_file(path: Path, size: int, age_seconds: float) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    stamp = time.time() - age_seconds
    os.utime(path, (stamp, stamp))
    return path


def test_quota_deletes_oldest_segments_across_cameras(tmp_path):
    oldest = _aged_file(tmp_path / "cam-a" / "a_old.mkv", 800, 300)
    middle = _aged_file(tmp_path / "cam-b" / "b_mid.mkv", 800, 200)
    newest = _aged_file(tmp_path / "cam-a" / "a_new.mkv", 800, 100)
    quota_gb = 1700 / (1024 ** 3)
    deleted = cleanup_storage(tmp_path, retention_days=0, max_archive_gb=quota_gb)
    assert oldest in deleted
    assert not oldest.exists()
    assert middle.exists()
    assert newest.exists()
    assert archive_usage_bytes(tmp_path) <= 1700


def test_emergency_floor_deletes_oldest_when_disk_is_low(tmp_path, monkeypatch):
    oldest = _aged_file(tmp_path / "cam" / "old.mkv", 100, 120)
    newest = _aged_file(tmp_path / "cam" / "new.mkv", 100, 90)
    calls = {"n": 0}

    def fake_free(_path):
        calls["n"] += 1
        return 0.2 if oldest.exists() else 1.5

    monkeypatch.setattr("nvr.recorder.storage.free_gb", fake_free)
    deleted = cleanup_storage(tmp_path, retention_days=0, max_archive_gb=1000, emergency_free_gb=1.0)
    assert oldest in deleted
    assert newest.exists()


def test_quota_setting_persists(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    path = tmp_path / "settings.json"
    settings = AppSettings()
    settings.recording.max_archive_gb = 50
    settings.recording.retention_days = 0
    save_settings(settings, path)
    loaded = load_settings(path)
    assert loaded.recording.max_archive_gb == 50
    assert loaded.recording.retention_days == 0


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
    deleted = cleanup_storage(tmp_path, retention_days=14, max_archive_gb=1000)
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
    later = folder / "abc123_20261229_102000.mkv"
    later.write_bytes(b"video2")
    items = list_recordings(tmp_path, camera_id="abc123", date_key="2026-12-29")
    assert items[0].ended_at == items[1].started_at
    top = folder / "abc123_ch0_20261229_103000.mkv"
    bottom = folder / "abc123_ch1_20261229_103000.mkv"
    top.write_bytes(b"top")
    bottom.write_bytes(b"bottom")
    channel_items = list_recordings(tmp_path, camera_id="abc123", date_key="2026-12-29")
    indexes = {item.path.name: item.channel_index for item in channel_items}
    assert indexes[top.name] == 0
    assert indexes[bottom.name] == 1
    assert indexes[rec.name] is None


def test_record_command_copy():
    cmd = build_record_command("ffmpeg", "rtsp://cam/stream", "out_%Y%m%d_%H%M%S.mkv", 600, "mkv")
    assert "-c:v" in cmd and "copy" in cmd
    assert "segment" in cmd
    assert "-rtsp_transport" in cmd
    assert cmd[-1].endswith(".mkv")
    file_cmd = build_record_command("ffmpeg", "/tmp/demo.mp4", "out_%Y%m%d_%H%M%S.mkv", 600, "mkv")
    assert "-rtsp_transport" not in file_cmd
    assert "-stream_loop" in file_cmd
