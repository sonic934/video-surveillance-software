"""Локальное хранение настроек."""

from __future__ import annotations

import json
import logging
import shutil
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
            if hasattr(camera, "_keep_cipher"):
                delattr(camera, "_keep_cipher")
        elif not password:
            keep_cipher = getattr(camera, "_keep_cipher", "")
            if keep_cipher:
                data["password"] = keep_cipher
        result.append(data)
    return result


def _decrypt_cameras(items: list[dict]) -> list[Camera]:
    cameras: list[Camera] = []
    for item in items:
        if not isinstance(item, dict):
            log.warning("Пропущена повреждённая запись камеры в настройках")
            continue
        data = dict(item)
        stored = data.get("password") or ""
        keep_cipher = ""
        if stored:
            try:
                data["password"] = decrypt_secret(stored)
            except Exception:
                log.exception("Не удалось расшифровать пароль камеры %s", data.get("name"))
                data["password"] = ""
                if is_encrypted(stored):
                    keep_cipher = stored
        try:
            camera = Camera.from_dict(data)
        except Exception:
            log.exception("Пропущена камера с повреждёнными полями %s", data.get("name"))
            continue
        if keep_cipher:
            camera._keep_cipher = keep_cipher
        cameras.append(camera)
    return cameras


def _encrypt_notify(data: dict, keep: dict | None = None) -> dict:
    result = dict(data or {})
    kept = keep or {}
    for key in ("telegram_token", "vk_token"):
        value = str(result.get(key) or "")
        if value and not is_encrypted(value):
            result[key] = encrypt_secret(value)
        elif not value and kept.get(key):
            result[key] = kept[key]
    return result


def _encrypt_remote_token(value: str) -> str:
    text = str(value or "")
    if text and not is_encrypted(text):
        return encrypt_secret(text)
    return text


def _decrypt_remote_token(value: str) -> tuple[str, str]:
    stored = str(value or "")
    if not stored:
        return "", ""
    try:
        return decrypt_secret(stored), ""
    except Exception:
        log.exception("Не удалось расшифровать код сопряжения")
        return "", stored if is_encrypted(stored) else ""


def _decrypt_notify(data: dict) -> tuple[dict, dict]:
    result = dict(data or {})
    keep: dict[str, str] = {}
    for key in ("telegram_token", "vk_token"):
        stored = str(result.get(key) or "")
        if not stored:
            continue
        try:
            result[key] = decrypt_secret(stored)
        except Exception:
            log.exception("Не удалось расшифровать токен уведомлений")
            result[key] = ""
            if is_encrypted(stored):
                keep[key] = stored
    return result, keep


def _notify_missing(data: dict | None) -> bool:
    notify = data or {}
    return not any(str(notify.get(key) or "") for key in ("telegram_token", "telegram_chat_id", "vk_token", "vk_peer_id"))


def _restore_notify_from_backup(file_path: Path, raw: dict, notify: dict) -> dict:
    if "notify" in raw and isinstance(raw.get("notify"), dict):
        return notify
    if not _notify_missing(notify):
        return notify
    backup = file_path.with_name(file_path.name + ".bak")
    if not backup.exists():
        return notify
    try:
        raw = json.loads(backup.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        log.exception("Не удалось прочитать резервную копию настроек")
        return notify
    restored = raw.get("notify") or {}
    if isinstance(restored, dict) and not _notify_missing(restored):
        log.warning("Уведомления восстановлены из %s", backup)
        return dict(restored)
    return notify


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
    cameras_raw = raw.get("cameras") or []
    if not isinstance(cameras_raw, list):
        cameras_raw = []
    cameras = _decrypt_cameras(cameras_raw)
    raw = dict(raw)
    raw["cameras"] = [c.to_dict() for c in cameras]
    notify_raw = raw.get("notify") or {}
    if not isinstance(notify_raw, dict):
        notify_raw = {}
    notify_raw = _restore_notify_from_backup(file_path, raw, notify_raw)
    notify, notify_keep = _decrypt_notify(notify_raw)
    raw["notify"] = notify
    remote_token, remote_keep = _decrypt_remote_token(raw.get("remote_token") or "")
    raw["remote_token"] = remote_token
    try:
        settings = AppSettings.from_dict(raw)
    except Exception:
        log.exception("Повреждён файл настроек, используются значения по умолчанию")
        settings = AppSettings()
        settings.recording.storage_path = str(default_storage_dir())
        settings.snapshot_path = str(default_snapshot_dir())
        return settings
    for loaded, original in zip(settings.cameras, cameras):
        keep_cipher = getattr(original, "_keep_cipher", "")
        if keep_cipher:
            loaded._keep_cipher = keep_cipher
    settings.cameras = cameras
    if not settings.visit_journal_default_on:
        for camera in settings.cameras:
            if not any(camera.channel_visit_enabled):
                camera.channel_visit_enabled = [True] * max(1, len(camera.channels()))
        settings.visit_journal_default_on = True
    settings._notify_keep = notify_keep
    settings._remote_keep = remote_keep
    if not settings.recording.storage_path:
        settings.recording.storage_path = str(default_storage_dir())
    if not settings.snapshot_path:
        settings.snapshot_path = str(default_snapshot_dir())
    log.info(
        "Настройки загружены: камер %s, telegram=%s, chat_id=%s, токен=%s",
        len(settings.cameras),
        bool((settings.notify or {}).get("telegram_enabled")),
        "задан" if (settings.notify or {}).get("telegram_chat_id") else "пусто",
        "задан" if (settings.notify or {}).get("telegram_token") or notify_keep.get("telegram_token") else "пусто",
    )
    return settings


def save_settings(settings: AppSettings, path: Path | None = None) -> None:
    file_path = path or config_path()
    file_path.parent.mkdir(parents=True, exist_ok=True)
    payload = settings.to_dict()
    payload["cameras"] = _encrypt_cameras(settings.cameras)
    payload["notify"] = _encrypt_notify(settings.notify, getattr(settings, "_notify_keep", None))
    remote_token = settings.remote_token
    if not remote_token and getattr(settings, "_remote_keep", ""):
        remote_token = settings._remote_keep
    payload["remote_token"] = _encrypt_remote_token(remote_token)
    if file_path.exists():
        backup = file_path.with_name(file_path.name + ".bak")
        try:
            shutil.copy2(file_path, backup)
        except OSError:
            log.exception("Не удалось сохранить резервную копию настроек")
    tmp = file_path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(file_path)
