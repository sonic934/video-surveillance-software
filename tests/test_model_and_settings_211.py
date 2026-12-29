import json
import sys
from pathlib import Path

import cv2
import pytest

from nvr.config import load_settings, save_settings
from nvr.credentials import encrypt_secret
from nvr.detect.objects import ObjectDetector, find_model
from nvr.models import AppSettings


def test_detector_loads_and_runs_from_cyrillic_path(tmp_path):
    if sys.platform != "win32":
        pytest.skip("кириллический путь проверяется на Windows")
    model = find_model()
    assert model is not None, "yolov8n.onnx должен быть в resources/models для Windows CI"
    folder = tmp_path / "Даниил" / "AppData" / "Local" / "Programs" / "OnvifNvr" / "_internal" / "models"
    folder.mkdir(parents=True)
    copied = folder / "yolov8n.onnx"
    copied.write_bytes(model.read_bytes())
    with pytest.raises(cv2.error):
        cv2.dnn.readNetFromONNX(str(copied))
    detector = ObjectDetector(copied)
    assert detector.available, detector.status_text()
    frame = cv2.imread(str(Path(__file__).parent / "fixtures" / "night_ir_people.jpg"))
    assert frame is not None
    found = detector.detect(frame, confidence=0.28, classes={"person", "vehicle"})
    assert any(item.kind == "person" for item in found), detector.status_text()
    assert "Модель загружена" in detector.status_text()


def test_failed_model_status_includes_exception(tmp_path):
    broken = tmp_path / "Даниил" / "yolov8n.onnx"
    broken.parent.mkdir()
    broken.write_bytes(b"not-an-onnx-model" + b"x" * 2000)
    detector = ObjectDetector(broken)
    assert not detector.available
    text = detector.status_text()
    assert "Модель не загружена" in text
    assert detector.load_error
    assert detector.load_error in text


def _legacy_settings(token_cipher: str) -> dict:
    return {
        "cameras": [
            {
                "id": "cam1",
                "name": "IP-Camera",
                "host": "10.213.15.55",
                "password": encrypt_secret("camera-secret"),
                "split_mode": "left_right",
            }
        ],
        "layout": 4,
        "recording": {
            "mode": "continuous",
            "storage_path": "C:/Users/Даниил/Videos/OnvifNvr",
            "max_archive_gb": 10.0,
            "retention_days": 7,
            "motion_threshold": 12.0,
            "smart_detect": True,
            "detect_person": True,
            "detect_vehicle": True,
        },
        "snapshot_path": "C:/Users/Даниил/Pictures/OnvifNvr",
        "notify": {
            "telegram_enabled": True,
            "telegram_token": token_cipher,
            "telegram_chat_id": "123456789",
            "vk_enabled": False,
            "vk_token": "",
            "vk_peer_id": "",
            "notify_person": True,
            "notify_vehicle": True,
            "notify_motion": False,
            "cooldown_seconds": 60,
            "camera_ids": [],
        },
        "autostart": True,
        "close_to_tray": True,
    }


def test_legacy_140_200_settings_survive_load_and_startup_save(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path / "Даниил" / "AppData" / "Roaming"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    path = tmp_path / "settings.json"
    path.write_text(json.dumps(_legacy_settings(encrypt_secret("tg-secret-token")), ensure_ascii=False, indent=2), encoding="utf-8")
    loaded = load_settings(path)
    assert loaded.recording.storage_path == "C:/Users/Даниил/Videos/OnvifNvr"
    assert loaded.recording.max_archive_gb == 10.0
    assert loaded.notify["telegram_enabled"] is True
    assert loaded.notify["telegram_token"] == "tg-secret-token"
    assert loaded.notify["telegram_chat_id"] == "123456789"
    assert loaded.cameras[0].password == "camera-secret"
    save_settings(loaded, path)
    again = load_settings(path)
    assert again.notify["telegram_enabled"] is True
    assert again.notify["telegram_token"] == "tg-secret-token"
    assert again.notify["telegram_chat_id"] == "123456789"
    assert again.recording.storage_path.endswith("Videos/OnvifNvr")
    raw = json.loads(path.read_text(encoding="utf-8"))
    assert "tg-secret-token" not in path.read_text(encoding="utf-8")
    assert raw["notify"]["telegram_chat_id"] == "123456789"
    assert path.with_name("settings.json.bak").exists()


def test_failed_notify_decrypt_does_not_wipe_token_on_save(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path / "AppData" / "Roaming"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    path = tmp_path / "settings.json"
    payload = _legacy_settings("dpapi:AAAA")
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    loaded = load_settings(path)
    assert loaded.notify["telegram_token"] == ""
    assert loaded.notify["telegram_chat_id"] == "123456789"
    assert loaded.notify["telegram_enabled"] is True
    save_settings(loaded, path)
    raw = json.loads(path.read_text(encoding="utf-8"))
    assert raw["notify"]["telegram_token"] == "dpapi:AAAA"
    assert raw["notify"]["telegram_chat_id"] == "123456789"
    assert raw["notify"]["telegram_enabled"] is True


def test_missing_notify_block_restored_from_backup(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path / "AppData" / "Roaming"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    path = tmp_path / "settings.json"
    good = _legacy_settings(encrypt_secret("tg-secret-token"))
    path.with_name("settings.json.bak").write_text(json.dumps(good, ensure_ascii=False, indent=2), encoding="utf-8")
    wiped = dict(good)
    wiped.pop("notify")
    path.write_text(json.dumps(wiped, ensure_ascii=False, indent=2), encoding="utf-8")
    loaded = load_settings(path)
    assert loaded.notify["telegram_token"] == "tg-secret-token"
    assert loaded.notify["telegram_chat_id"] == "123456789"
    assert loaded.recording.max_archive_gb == 10.0
