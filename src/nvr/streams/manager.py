"""Менеджер потоков: один декодер на каждый нужный RTSP-поток камеры."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable

import numpy as np

from nvr.models import STREAM_AUTO, STREAM_MAIN, STREAM_SUB, Camera, VirtualChannel
from nvr.streams.crop import crop_frame
from nvr.streams.decoder import StreamDecoder

log = logging.getLogger(__name__)


def channel_quality(preference: str, enlarged: bool) -> str:
    """Какой поток открывать для канала: auto = sub в сетке и main при увеличении."""
    if preference == STREAM_MAIN:
        return STREAM_MAIN
    if preference == STREAM_SUB:
        return STREAM_SUB
    return STREAM_MAIN if enlarged else STREAM_SUB


def needed_qualities(
    camera: Camera,
    enlarged_key: str = "",
    visible_keys: set[str] | None = None,
) -> set[str]:
    """Потоки, которые нужно декодировать для камеры.

    Видимые каналы задают качество. Скрытые половины двухлинзовой камеры
    не открывают второй поток. Если камеры нет на экране, остаётся sub
    для детекции движения.
    """
    needed: set[str] = set()
    for channel in camera.channels():
        if enlarged_key:
            if channel.key != enlarged_key:
                continue
        elif visible_keys is not None and channel.key not in visible_keys:
            continue
        needed.add(channel_quality(channel.stream or STREAM_AUTO, channel.key == enlarged_key))
    return needed or {STREAM_SUB}


class CameraStream:
    def __init__(self, camera: Camera) -> None:
        self.camera = camera
        self.quality = "sub"  # последний запрошенный одиночный режим, для совместимости
        self.decoders: dict[str, StreamDecoder] = {}
        self.decoder_status: dict[str, str] = {}
        self.status = "stopped"
        self._listeners: list[Callable[[str, np.ndarray], None]] = []
        self._status_listeners: list[Callable[[str, str], None]] = []
        self._lock = threading.Lock()
        self._bound = False

    @property
    def decoder(self) -> StreamDecoder | None:
        if not self.decoders:
            return None
        return next(iter(self.decoders.values()))

    def url_for(self, quality: str) -> str:
        if quality == "main":
            return self.camera.main_rtsp or self.camera.sub_rtsp
        return self.camera.sub_rtsp or self.camera.main_rtsp

    def add_listener(self, callback: Callable[[str, np.ndarray], None]) -> None:
        self._listeners.append(callback)

    def add_status_listener(self, callback: Callable[[str, str], None]) -> None:
        self._status_listeners.append(callback)

    def start(self, quality: str = "sub") -> None:
        self.ensure_qualities({quality})

    def ensure_qualities(self, qualities: set[str]) -> None:
        wanted: dict[str, str] = {}
        for quality in qualities:
            url = self.url_for(quality)
            if url:
                wanted[url] = quality
        if not wanted:
            self.stop()
            self.status = "no-url"
            self._emit_status("no-url")
            return
        self.quality = "main" if "main" in qualities else "sub"
        for url in list(self.decoders):
            if url not in wanted:
                decoder = self.decoders.pop(url)
                decoder.stop()
                self.decoder_status.pop(url, None)
        for url in wanted:
            decoder = self.decoders.get(url)
            if decoder is None:
                decoder = StreamDecoder(
                    url=url,
                    on_frame=self._on_frame,
                    on_status=self._status_callback(url),
                    name=f"{self.camera.name}",
                )
                self.decoders[url] = decoder
                decoder.start()
            elif decoder.status == "stopped" or not decoder.is_alive():
                if not decoder.is_alive() and decoder.status != "stopped":
                    log.warning("Поток %s: декодер остановился, запускаю снова", self.camera.name)
                decoder.start()
        self._publish_status()

    def request_stop(self) -> None:
        for decoder in list(self.decoders.values()):
            decoder.request_stop()

    def stop(self, timeout: float = 0.4) -> None:
        for decoder in list(self.decoders.values()):
            decoder.stop(timeout=timeout)
        self.decoders.clear()
        self.decoder_status.clear()
        self.status = "stopped"

    def latest_frame(self, quality: str | None = None) -> np.ndarray | None:
        if quality:
            url = self.url_for(quality)
            decoder = self.decoders.get(url)
            if decoder is None:
                return None
            return decoder.latest_frame()
        for preferred in ("main", "sub"):
            frame = self.latest_frame(preferred)
            if frame is not None:
                return frame
        for decoder in self.decoders.values():
            frame = decoder.latest_frame()
            if frame is not None:
                return frame
        return None

    def latest_channel_frame(self, channel: VirtualChannel, enlarged: bool = False) -> np.ndarray | None:
        quality = channel_quality(channel.stream or STREAM_AUTO, enlarged)
        frame = self.latest_frame(quality)
        if frame is None:
            frame = self.latest_frame()
        if frame is None:
            return None
        return crop_frame(frame, channel.crop)

    def _status_callback(self, url: str) -> Callable[[str], None]:
        def _on_status(status: str) -> None:
            self.decoder_status[url] = status
            self._publish_status()

        return _on_status

    def _publish_status(self) -> None:
        statuses = list(self.decoder_status.values())
        if not statuses:
            status = self.status if self.status == "no-url" else "stopped"
        elif any(item == "live" for item in statuses):
            status = "live"
        elif any(item == "connecting" for item in statuses):
            status = "connecting"
        elif any(item == "reconnecting" for item in statuses):
            status = "reconnecting"
        elif any(item == "offline" for item in statuses):
            status = "offline"
        else:
            status = statuses[0]
        if status != self.status:
            self.status = status
            self._emit_status(status)
        else:
            self.status = status

    def _on_frame(self, frame: np.ndarray) -> None:
        for callback in list(self._listeners):
            try:
                callback(self.camera.id, frame)
            except Exception:
                log.exception("Слушатель кадра камеры %s", self.camera.name)

    def _emit_status(self, status: str) -> None:
        for callback in list(self._status_listeners):
            try:
                callback(self.camera.id, status)
            except Exception:
                log.exception("Слушатель статуса камеры %s", self.camera.name)


class StreamManager:
    def __init__(self) -> None:
        self._streams: dict[str, CameraStream] = {}
        self._lock = threading.Lock()

    def get(self, camera_id: str) -> CameraStream | None:
        return self._streams.get(camera_id)

    def ensure(self, camera: Camera, qualities: str | set[str] = "sub") -> CameraStream:
        wanted = {qualities} if isinstance(qualities, str) else set(qualities)
        with self._lock:
            stream = self._streams.get(camera.id)
            if stream is None:
                stream = CameraStream(camera)
                self._streams[camera.id] = stream
            else:
                stream.camera = camera
            stream.ensure_qualities(wanted or {"sub"})
            return stream

    def set_quality(self, camera_id: str, quality: str) -> None:
        stream = self._streams.get(camera_id)
        if stream:
            stream.start(quality)

    def stop(self, camera_id: str) -> None:
        with self._lock:
            stream = self._streams.pop(camera_id, None)
        if stream:
            stream.stop()

    def request_stop_all(self) -> None:
        with self._lock:
            streams = list(self._streams.values())
        for stream in streams:
            stream.request_stop()

    def stop_all(self, timeout: float = 1.5) -> None:
        with self._lock:
            streams = list(self._streams.values())
            self._streams.clear()
        for stream in streams:
            stream.request_stop()
        deadline = time.time() + max(0.0, timeout)
        for stream in streams:
            remain = max(0.0, deadline - time.time())
            stream.stop(timeout=remain)

    def sync(self, cameras: list[Camera], quality_by_camera: dict[str, str | set[str]] | None = None) -> None:
        quality_by_camera = quality_by_camera or {}
        wanted = {c.id: c for c in cameras if c.enabled}
        for camera_id in list(self._streams):
            if camera_id not in wanted:
                self.stop(camera_id)
        for camera in wanted.values():
            self.ensure(camera, quality_by_camera.get(camera.id, "sub"))
