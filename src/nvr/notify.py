"""Тревожные уведомления в Telegram и VK со снимком."""

from __future__ import annotations

import json
import logging
import os
import sys
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import requests

from nvr.bootlog import redact_secrets
from nvr.paths import app_data_dir

log = logging.getLogger(__name__)

CONNECT_TIMEOUT = 4.0
READ_TIMEOUT = 8.0
COLLAPSE_AFTER = 4
DELAY_MARK_SECONDS = 20.0
MAX_BACKOFF = 120.0
BEST_SNAPSHOTS = 3


@dataclass
class NotifySettings:
    telegram_enabled: bool = False
    telegram_token: str = ""
    telegram_chat_id: str = ""
    telegram_proxy: str = ""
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
            "telegram_proxy": self.telegram_proxy,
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
            telegram_proxy=str(data.get("telegram_proxy") or ""),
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

    def vk_configured(self) -> bool:
        return bool(self.vk_token and self.vk_peer_id)


def _proxies(proxy: str) -> dict[str, str] | None:
    text = (proxy or "").strip()
    if not text:
        return None
    return {"http": text, "https": text}


def _timeout() -> tuple[float, float]:
    return (CONNECT_TIMEOUT, READ_TIMEOUT)


def queue_dir() -> Path:
    path = app_data_dir() / "notify_queue"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _queue_index() -> Path:
    return queue_dir() / "pending.json"


def delayed_text(text: str, created_at: str, now: datetime | None = None) -> str:
    moment = now or datetime.now()
    try:
        created = datetime.fromisoformat(created_at)
    except ValueError:
        created = moment
    if (moment - created).total_seconds() < DELAY_MARK_SECONDS:
        return text
    return f"задержано, событие в {created.strftime('%H:%M')}\n{text}"


class AlarmNotifier:
    def __init__(self, root: Path | None = None) -> None:
        self._last: dict[str, float] = {}
        self._root = root
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._deliver_lock = threading.Lock()
        self._worker: threading.Thread | None = None
        self._stop = threading.Event()
        self.settings = NotifySettings()
        self.telegram_status = "выключен"
        self.vk_status = "выключен"
        self.last_error = ""

    def bind_settings(self, settings: NotifySettings) -> None:
        self.settings = settings
        self._start_worker()
        if not settings.telegram_enabled:
            self.telegram_status = "выключен"
        if not settings.vk_configured():
            self.vk_status = "не настроен"
        elif not settings.vk_enabled:
            self.vk_status = "запасной"
        self._wake.set()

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

    def send(self, settings: NotifySettings, text: str, jpeg: bytes | None = None, confidence: float = 0.0) -> list[str]:
        """Пишет тревогу на диск и сразу возвращается. Сеть остаётся в фоновом потоке."""
        self.settings = settings
        item_id = uuid.uuid4().hex
        jpeg_name = ""
        if jpeg:
            jpeg_name = f"{item_id}.jpg"
            try:
                self._jpeg_path(jpeg_name).write_bytes(jpeg)
            except OSError:
                log.exception("Не удалось сохранить снимок тревоги")
                jpeg_name = ""
        item = {
            "id": item_id,
            "created_at": datetime.now().isoformat(timespec="seconds"),
            "text": text,
            "jpeg": jpeg_name,
            "confidence": float(confidence or 0.0),
            "telegram_done": not settings.telegram_enabled,
            "vk_done": False,
            "vk_fallback_done": False,
            "attempts": 0,
            "next_try": 0.0,
        }
        with self._lock:
            items = self._load_items()
            items.append(item)
            self._save_items(items)
        self._start_worker()
        self._wake.set()
        return []

    def _ensure_worker(self) -> None:
        if self._worker is None or not self._worker.is_alive():
            self._start_worker()

    def pending_count(self) -> int:
        self._ensure_worker()
        with self._lock:
            return len(self._load_items())

    def status_text(self) -> str:
        queued = self.pending_count()
        parts = [
            f"Telegram: {self.telegram_status}",
            f"VK: {self.vk_status}",
        ]
        if queued:
            parts.append(f"в очереди {queued}")
        if self.last_error:
            parts.append(self.last_error)
        return ". ".join(parts)

    def flush_once(self) -> None:
        """Один проход очереди. Для тестов и фонового потока."""
        self._deliver_due()

    def _start_worker(self) -> None:
        if self._worker is not None and self._worker.is_alive():
            return
        self._worker = threading.Thread(target=self._run, name="notify-queue", daemon=True)
        self._worker.start()

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self._wake.wait(2.0)
                self._wake.clear()
                time.sleep(0.35)
                self._deliver_due()
                self._probe_if_idle()
            except Exception:
                log.exception("Очередь уведомлений: ошибка, поток продолжает работу")
                time.sleep(1.0)

    def _probe_if_idle(self) -> None:
        settings = self.settings
        if not settings.telegram_enabled or not settings.telegram_token:
            return
        if self.pending_count():
            return
        now = time.time()
        if now - getattr(self, "_probed_at", 0.0) < 30:
            return
        self._probed_at = now
        try:
            probe_telegram(settings.telegram_token, settings.telegram_proxy)
            self.telegram_status = "доступен"
            self.last_error = ""
        except Exception as exc:
            self.telegram_status = "нет связи"
            self.last_error = redact_secrets(str(exc))[:180]

    def _deliver_due(self) -> None:
        with self._deliver_lock:
            self._deliver_due_locked()

    def _deliver_due_locked(self) -> None:
        settings = self.settings
        now = time.time()
        with self._lock:
            items = self._load_items()
        due = [item for item in items if float(item.get("next_try") or 0) <= now]
        if not due:
            return
        telegram_pending = [item for item in due if settings.telegram_enabled and not item.get("telegram_done")]
        if len(telegram_pending) >= COLLAPSE_AFTER or (
            len(telegram_pending) >= 2 and self._oldest_age(telegram_pending) >= 120
        ):
            self._deliver_collapsed(settings, telegram_pending)
        else:
            for item in due:
                self._deliver_item(settings, item)
        self._drop_finished()

    def _deliver_item(self, settings: NotifySettings, item: dict) -> None:
        text = delayed_text(str(item.get("text") or ""), str(item.get("created_at") or ""))
        jpeg = self._read_jpeg(item)
        telegram_failed = False
        if settings.telegram_enabled and not item.get("telegram_done"):
            try:
                send_telegram(settings.telegram_token, settings.telegram_chat_id, text, jpeg, proxy=settings.telegram_proxy)
                item["telegram_done"] = True
                self.telegram_status = "доступен"
                self.last_error = ""
            except Exception as exc:
                telegram_failed = True
                item["attempts"] = int(item.get("attempts") or 0) + 1
                item["next_try"] = time.time() + min(MAX_BACKOFF, 2 ** min(item["attempts"], 6))
                self.telegram_status = "нет связи"
                self.last_error = redact_secrets(str(exc))[:180]
                log.warning("Telegram: нет связи, тревога остаётся в очереди: %s", self.last_error)
        if settings.vk_enabled and not item.get("vk_done"):
            self._send_vk_item(settings, item, text, jpeg, primary=True)
        elif telegram_failed and settings.vk_configured() and not item.get("vk_fallback_done") and not item.get("vk_done"):
            self._send_vk_item(settings, item, text, jpeg, primary=False)
        self._replace_item(item)

    def _deliver_collapsed(self, settings: NotifySettings, items: list[dict]) -> None:
        ordered = sorted(items, key=lambda item: str(item.get("created_at") or ""))
        first = ordered[0].get("created_at") or ""
        last = ordered[-1].get("created_at") or ""
        summary = (
            f"задержано, событий {len(ordered)}, с {self._clock(first)} до {self._clock(last)}. "
            "Ниже лучшие снимки."
        )
        best = sorted(ordered, key=lambda item: float(item.get("confidence") or 0.0), reverse=True)[:BEST_SNAPSHOTS]
        try:
            send_telegram(settings.telegram_token, settings.telegram_chat_id, summary, None, proxy=settings.telegram_proxy)
            for item in best:
                jpeg = self._read_jpeg(item)
                caption = delayed_text(str(item.get("text") or ""), str(item.get("created_at") or ""))
                send_telegram(settings.telegram_token, settings.telegram_chat_id, caption, jpeg, proxy=settings.telegram_proxy)
            self.telegram_status = "доступен"
            self.last_error = ""
            for item in ordered:
                item["telegram_done"] = True
                self._replace_item(item)
        except Exception as exc:
            self.telegram_status = "нет связи"
            self.last_error = redact_secrets(str(exc))[:180]
            log.warning("Telegram: сводка очереди не ушла: %s", self.last_error)
            for item in ordered:
                item["attempts"] = int(item.get("attempts") or 0) + 1
                item["next_try"] = time.time() + min(MAX_BACKOFF, 2 ** min(item["attempts"], 6))
                if settings.vk_configured() and not item.get("vk_fallback_done") and not item.get("vk_done"):
                    text = delayed_text(str(item.get("text") or ""), str(item.get("created_at") or ""))
                    self._send_vk_item(settings, item, text, self._read_jpeg(item), primary=False)
                self._replace_item(item)

    def _send_vk_item(self, settings: NotifySettings, item: dict, text: str, jpeg: bytes | None, primary: bool) -> None:
        try:
            send_vk(settings.vk_token, settings.vk_peer_id, text, jpeg)
            if primary:
                item["vk_done"] = True
            else:
                item["vk_fallback_done"] = True
            self.vk_status = "доступен"
        except Exception as exc:
            self.vk_status = "нет связи"
            self.last_error = redact_secrets(str(exc))[:180]
            log.warning("VK: не удалось отправить тревогу: %s", self.last_error)
            if primary:
                item["attempts"] = int(item.get("attempts") or 0) + 1
                item["next_try"] = time.time() + min(MAX_BACKOFF, 2 ** min(item["attempts"], 6))

    def _drop_finished(self) -> None:
        with self._lock:
            kept = []
            for item in self._load_items():
                telegram_pending = self.settings.telegram_enabled and not item.get("telegram_done")
                vk_pending = self.settings.vk_enabled and not item.get("vk_done")
                if telegram_pending or vk_pending:
                    kept.append(item)
                    continue
                jpeg = str(item.get("jpeg") or "")
                if jpeg:
                    try:
                        self._jpeg_path(jpeg).unlink(missing_ok=True)
                    except OSError:
                        pass
            self._save_items(kept)

    def _replace_item(self, item: dict) -> None:
        with self._lock:
            items = self._load_items()
            for index, current in enumerate(items):
                if current.get("id") == item.get("id"):
                    items[index] = item
                    break
            self._save_items(items)

    def _load_items(self) -> list[dict]:
        path = self._index_path()
        if not path.exists():
            return []
        last_error: Exception | None = None
        for attempt in range(6):
            try:
                with _queue_file_lock(path.with_suffix(".lock")):
                    data = json.loads(path.read_text(encoding="utf-8"))
                return data if isinstance(data, list) else []
            except (OSError, json.JSONDecodeError) as exc:
                last_error = exc
                time.sleep(0.05 * (attempt + 1))
        log.warning("Не удалось прочитать очередь уведомлений: %s", last_error)
        return []

    def _save_items(self, items: list[dict]) -> None:
        path = self._index_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f"pending.{os.getpid()}.tmp")
        payload = json.dumps(items, ensure_ascii=False)
        last_error: OSError | None = None
        for attempt in range(8):
            try:
                with _queue_file_lock(path.with_suffix(".lock")):
                    tmp.write_text(payload, encoding="utf-8")
                    os.replace(tmp, path)
                return
            except OSError as exc:
                last_error = exc
                time.sleep(0.05 * (attempt + 1))
        if last_error is not None:
            raise last_error

    def _index_path(self) -> Path:
        if self._root is not None:
            self._root.mkdir(parents=True, exist_ok=True)
            return self._root / "pending.json"
        return _queue_index()

    def _jpeg_path(self, name: str) -> Path:
        root = self._root if self._root is not None else queue_dir()
        root.mkdir(parents=True, exist_ok=True)
        return root / name

    def _read_jpeg(self, item: dict) -> bytes | None:
        name = str(item.get("jpeg") or "")
        if not name:
            return None
        path = self._jpeg_path(name)
        try:
            return path.read_bytes()
        except OSError:
            return None

    @staticmethod
    def _oldest_age(items: list[dict]) -> float:
        oldest = time.time()
        for item in items:
            try:
                created = datetime.fromisoformat(str(item.get("created_at") or "")).timestamp()
            except ValueError:
                continue
            oldest = min(oldest, created)
        return max(0.0, time.time() - oldest)

    @staticmethod
    def _clock(value: str) -> str:
        try:
            return datetime.fromisoformat(value).strftime("%H:%M")
        except ValueError:
            return value


class _queue_file_lock:
    """Межпроцессная блокировка файла очереди. На Windows файл может быть занят другим процессом."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._handle = None

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._handle = open(self.path, "a+b")
        if sys.platform == "win32":
            import msvcrt

            deadline = time.time() + 2.0
            while True:
                try:
                    self._handle.seek(0)
                    msvcrt.locking(self._handle.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    if time.time() >= deadline:
                        raise
                    time.sleep(0.05)
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        handle = self._handle
        self._handle = None
        if handle is None:
            return
        try:
            if sys.platform == "win32":
                import msvcrt

                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        except OSError:
            pass
        handle.close()


def send_telegram(
    token: str,
    chat_id: str,
    text: str,
    jpeg: bytes | None = None,
    proxy: str = "",
) -> None:
    if not token or not chat_id:
        raise ValueError("Укажите токен бота и chat id")
    proxies = _proxies(proxy)
    if jpeg:
        response = requests.post(
            f"https://api.telegram.org/bot{token}/sendPhoto",
            data={"chat_id": chat_id, "caption": text[:1000]},
            files={"photo": ("alarm.jpg", jpeg, "image/jpeg")},
            timeout=_timeout(),
            proxies=proxies,
        )
    else:
        response = requests.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            data={"chat_id": chat_id, "text": text[:4000]},
            timeout=_timeout(),
            proxies=proxies,
        )
    payload = response.json()
    if not payload.get("ok"):
        raise RuntimeError(payload.get("description") or response.text[:200])


def probe_telegram(token: str, proxy: str = "") -> None:
    if not token:
        raise ValueError("Укажите токен бота")
    response = requests.get(
        f"https://api.telegram.org/bot{token}/getMe",
        timeout=_timeout(),
        proxies=_proxies(proxy),
    )
    payload = response.json()
    if not payload.get("ok"):
        raise RuntimeError(payload.get("description") or response.text[:200])


def send_vk(token: str, peer_id: str, text: str, jpeg: bytes | None = None) -> None:
    if not token or not peer_id:
        raise ValueError("Укажите токен сообщества и peer id")
    attachment = ""
    timeout = _timeout()
    if jpeg:
        upload = requests.get(
            "https://api.vk.com/method/photos.getMessagesUploadServer",
            params={"access_token": token, "peer_id": peer_id, "v": "5.199"},
            timeout=timeout,
        ).json()
        if "error" in upload:
            raise RuntimeError(upload["error"].get("error_msg") or "VK upload server")
        upload_url = str(upload["response"]["upload_url"] or "")
        if not upload_url.lower().startswith("https://"):
            raise RuntimeError("VK upload server")
        posted = requests.post(upload_url, files={"photo": ("alarm.jpg", jpeg, "image/jpeg")}, timeout=timeout).json()
        saved = requests.get(
            "https://api.vk.com/method/photos.saveMessagesPhoto",
            params={
                "access_token": token,
                "photo": posted.get("photo"),
                "server": posted.get("server"),
                "hash": posted.get("hash"),
                "v": "5.199",
            },
            timeout=timeout,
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
        timeout=timeout,
    ).json()
    if "error" in sent:
        raise RuntimeError(sent["error"].get("error_msg") or "VK send")
