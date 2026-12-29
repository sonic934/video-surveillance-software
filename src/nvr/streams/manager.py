"""Менеджер потоков: один декодер на физическую камеру, кадры режутся на каналы."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable

import numpy as np

from nvr.models import Camera, VirtualChannel
from nvr.streams.crop import crop_frame
from nvr.streams.decoder import StreamDecoder

log = logging.getLogger(__name__)


class CameraStream:
    def __init__(self, camera: Camera) -> None:
        self.camera = camera
        self.quality = "sub"  # sub | main
        self.decoder: StreamDecoder | None = None
        self.status = "stopped"
        self._listeners: list[Callable[[str, np.ndarray], None]] = []
        self._status_listeners: list[Callable[[str, str], None]] = []
        self._lock = threading.Lock()
        self._bound = False

    def url_for(self, quality: str) -> str:
        if quality == "main":
            return self.camera.main_rtsp or self.camera.sub_rtsp
        return self.camera.sub_rtsp or self.camera.main_rtsp

    def add_listener(self, callback: Callable[[str, np.ndarray], None]) -> None:
        self._listeners.append(callback)

    def add_status_listener(self, callback: Callable[[str, str], None]) -> None:
        self._status_listeners.append(callback)

    def start(self, quality: str = "sub") -> None:
        url = self.url_for(quality)
        if not url:
            self.status = "no-url"
            self._emit_status("no-url")
            return
        if self.decoder and self.quality == quality and self.decoder.url == url:
            if self.decoder.status == "stopped":
                self.decoder.start()
            return
        self.stop()
        self.quality = quality
        self.decoder = StreamDecoder(
            url=url,
            on_frame=self._on_frame,
            on_status=self._on_status,
            name=self.camera.name,
        )
        self.decoder.start()

    def stop(self) -> None:
        if self.decoder:
            self.decoder.stop()
            self.decoder = None
        self.status = "stopped"

    def latest_frame(self) -> np.ndarray | None:
        if not self.decoder:
            return None
        return self.decoder.latest_frame()

    def latest_channel_frame(self, channel: VirtualChannel) -> np.ndarray | None:
        frame = self.latest_frame()
        if frame is None:
            return None
        return crop_frame(frame, channel.crop)

    def _on_frame(self, frame: np.ndarray) -> None:
        for callback in list(self._listeners):
            try:
                callback(self.camera.id, frame)
            except Exception:
                log.exception("Слушатель кадра камеры %s", self.camera.name)

    def _on_status(self, status: str) -> None:
        self.status = status
        self._emit_status(status)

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

    def ensure(self, camera: Camera, quality: str = "sub") -> CameraStream:
        with self._lock:
            stream = self._streams.get(camera.id)
            if stream is None:
                stream = CameraStream(camera)
                self._streams[camera.id] = stream
            else:
                stream.camera = camera
            stream.start(quality)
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

    def stop_all(self) -> None:
        with self._lock:
            streams = list(self._streams.values())
            self._streams.clear()
        for stream in streams:
            stream.stop()

    def sync(self, cameras: list[Camera], quality_by_camera: dict[str, str] | None = None) -> None:
        quality_by_camera = quality_by_camera or {}
        wanted = {c.id: c for c in cameras if c.enabled}
        for camera_id in list(self._streams):
            if camera_id not in wanted:
                self.stop(camera_id)
        for camera in wanted.values():
            self.ensure(camera, quality_by_camera.get(camera.id, "sub"))
