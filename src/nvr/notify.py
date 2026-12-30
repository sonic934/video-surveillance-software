"""Тревожные уведомления в Telegram и VK со снимком."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field

import requests

log = logging.getLogger(__name__)


@dataclass
class NotifySettings:
    telegram_enabled: bool = False
    telegram_token: str = ""
    telegram_chat_id: str = ""
    vk_enabled: bool = False
    vk_token: str = ""
    vk_peer_id: str = ""
    cooldown_seconds: int = 60
    notify_person: bool = True
    notify_vehicle: bool = True
    notify_motion: bool = False
    notify_recording: bool = True
    notify_visit: bool = False
    notify_daily_summary: bool = False
    camera_ids: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "telegram_enabled": self.telegram_enabled,
            "telegram_token": self.telegram_token,
            "telegram_chat_id": self.telegram_chat_id,
            "vk_enabled": self.vk_enabled,
            "vk_token": self.vk_token,
            "vk_peer_id": self.vk_peer_id,
            "cooldown_seconds": self.cooldown_seconds,
            "notify_person": self.notify_person,
            "notify_vehicle": self.notify_vehicle,
            "notify_motion": self.notify_motion,
            "notify_recording": self.notify_recording,
            "notify_visit": self.notify_visit,
            "notify_daily_summary": self.notify_daily_summary,
            "camera_ids": list(self.camera_ids),
        }

    @classmethod
    def from_dict(cls, data: dict | None) -> "NotifySettings":
        data = data or {}
        settings = cls(
            telegram_enabled=bool(data.get("telegram_enabled", False)),
            telegram_token=str(data.get("telegram_token") or ""),
            telegram_chat_id=str(data.get("telegram_chat_id") or ""),
            vk_enabled=bool(data.get("vk_enabled", False)),
            vk_token=str(data.get("vk_token") or ""),
            vk_peer_id=str(data.get("vk_peer_id") or ""),
            cooldown_seconds=int(data.get("cooldown_seconds") or 60),
            notify_person=bool(data.get("notify_person", True)),
            notify_vehicle=bool(data.get("notify_vehicle", True)),
            notify_motion=bool(data.get("notify_motion", False)),
            notify_recording=bool(data.get("notify_recording", True)),
            notify_visit=bool(data.get("notify_visit", False)),
            notify_daily_summary=bool(data.get("notify_daily_summary", False)),
            camera_ids=[str(item) for item in (data.get("camera_ids") or [])],
        )
        settings.cooldown_seconds = max(5, settings.cooldown_seconds)
        return settings


class AlarmNotifier:
    def __init__(self) -> None:
        self._last: dict[str, float] = {}

    def allows(self, settings: NotifySettings, camera_id: str, kind: str, track_key: str = "") -> bool:
        if kind == "person" and not settings.notify_person:
            return False
        if kind == "vehicle" and not settings.notify_vehicle:
            return False
        if kind == "motion" and not settings.notify_motion:
            return False
        if settings.camera_ids and camera_id not in settings.camera_ids:
            return False
        key = f"{camera_id}:{kind}:{track_key}" if track_key else f"{camera_id}:{kind}"
        now = time.time()
        last = self._last.get(key, 0.0)
        if now - last < settings.cooldown_seconds:
            return False
        self._last[key] = now
        return True

    def send(self, settings: NotifySettings, text: str, jpeg: bytes | None = None) -> list[str]:
        errors: list[str] = []
        if settings.telegram_enabled:
            try:
                send_telegram(settings.telegram_token, settings.telegram_chat_id, text, jpeg)
            except Exception as exc:
                log.exception("Telegram: не удалось отправить тревогу")
                errors.append(f"Telegram: {exc}")
        if settings.vk_enabled:
            try:
                send_vk(settings.vk_token, settings.vk_peer_id, text, jpeg)
            except Exception as exc:
                log.exception("VK: не удалось отправить тревогу")
                errors.append(f"VK: {exc}")
        return errors


def send_telegram(token: str, chat_id: str, text: str, jpeg: bytes | None = None) -> None:
    if not token or not chat_id:
        raise ValueError("Укажите токен бота и chat id")
    if jpeg:
        response = requests.post(
            f"https://api.telegram.org/bot{token}/sendPhoto",
            data={"chat_id": chat_id, "caption": text[:1000]},
            files={"photo": ("alarm.jpg", jpeg, "image/jpeg")},
            timeout=20,
        )
    else:
        response = requests.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            data={"chat_id": chat_id, "text": text[:4000]},
            timeout=20,
        )
    payload = response.json()
    if not payload.get("ok"):
        raise RuntimeError(payload.get("description") or response.text[:200])


def send_vk(token: str, peer_id: str, text: str, jpeg: bytes | None = None) -> None:
    if not token or not peer_id:
        raise ValueError("Укажите токен сообщества и peer id")
    attachment = ""
    if jpeg:
        upload = requests.get(
            "https://api.vk.com/method/photos.getMessagesUploadServer",
            params={"access_token": token, "peer_id": peer_id, "v": "5.199"},
            timeout=20,
        ).json()
        if "error" in upload:
            raise RuntimeError(upload["error"].get("error_msg") or "VK upload server")
        upload_url = upload["response"]["upload_url"]
        posted = requests.post(upload_url, files={"photo": ("alarm.jpg", jpeg, "image/jpeg")}, timeout=30).json()
        saved = requests.get(
            "https://api.vk.com/method/photos.saveMessagesPhoto",
            params={
                "access_token": token,
                "photo": posted.get("photo"),
                "server": posted.get("server"),
                "hash": posted.get("hash"),
                "v": "5.199",
            },
            timeout=20,
        ).json()
        if "error" in saved:
            raise RuntimeError(saved["error"].get("error_msg") or "VK save photo")
        photo = saved["response"][0]
        attachment = f"photo{photo['owner_id']}_{photo['id']}"
    sent = requests.get(
        "https://api.vk.com/method/messages.send",
        params={
            "access_token": token,
            "peer_id": peer_id,
            "message": text[:4000],
            "attachment": attachment,
            "random_id": int(time.time() * 1000) % 2_000_000_000,
            "v": "5.199",
        },
        timeout=20,
    ).json()
    if "error" in sent:
        raise RuntimeError(sent["error"].get("error_msg") or "VK send")
