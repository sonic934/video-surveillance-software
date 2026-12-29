"""Локальное хранение настроек."""

from __future__ import annotations

import json
import logging
from pathlib import Path

from nvr.credentials import decrypt_secret, encrypt_secret, is_encrypted
from nvr.models import AppSettings, Camera
from nvr.paths import app_data_dir, default_snapshot_dir, default_storage_dir

log = logging.getLogger(__name__)

CONFIG_NAME = "settings.json"


def config_path() -> Path:
    return app_data_dir() / CONFIG_NAME


def _encrypt_cameras(cameras: list[Camera]) -> list[dict]:
    result = []
    for camera in cameras:
        data = camera.to_dict()
        password = data.get("password") or ""
        if password and not is_encrypted(password):
            data["password"] = encrypt_secret(password)
        result.append(data)
    return result


def _decrypt_cameras(items: list[dict]) -> list[Camera]:
    cameras: list[Camera] = []
    for item in items:
        data = dict(item)
        stored = data.get("password") or ""
        if stored:
            try:
                data["password"] = decrypt_secret(stored)
            except Exception:
                log.exception("Не удалось расшифровать пароль камеры %s", data.get("name"))
                data["password"] = ""
        cameras.append(Camera.from_dict(data))
    return cameras


def load_settings(path: Path | None = None) -> AppSettings:
    file_path = path or config_path()
    if not file_path.exists():
        settings = AppSettings()
        settings.recording.storage_path = str(default_storage_dir())
        settings.snapshot_path = str(default_snapshot_dir())
        return settings
    try:
        raw = json.loads(file_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        log.exception("Повреждён файл настроек, используются значения по умолчанию")
        settings = AppSettings()
        settings.recording.storage_path = str(default_storage_dir())
        settings.snapshot_path = str(default_snapshot_dir())
        return settings
    cameras = _decrypt_cameras(raw.get("cameras") or [])
    raw = dict(raw)
    raw["cameras"] = [c.to_dict() for c in cameras]
    settings = AppSettings.from_dict(raw)
    settings.cameras = cameras
    if not settings.recording.storage_path:
        settings.recording.storage_path = str(default_storage_dir())
    if not settings.snapshot_path:
        settings.snapshot_path = str(default_snapshot_dir())
    return settings


def save_settings(settings: AppSettings, path: Path | None = None) -> None:
    file_path = path or config_path()
    file_path.parent.mkdir(parents=True, exist_ok=True)
    payload = settings.to_dict()
    payload["cameras"] = _encrypt_cameras(settings.cameras)
    tmp = file_path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(file_path)
