"""Декодирование RTSP/файла с автопереподключением. Один захват на камеру."""

from __future__ import annotations

import logging
import os
import threading
import time
from collections.abc import Callable

import cv2
import numpy as np

log = logging.getLogger(__name__)

# TCP надёжнее UDP для большинства ONVIF-камер.
os.environ.setdefault("OPENCV_FFMPEG_CAPTURE_OPTIONS", "rtsp_transport;tcp|stimeout;5000000")


class StreamDecoder:
    def __init__(
        self,
        url: str,
        on_frame: Callable[[np.ndarray], None] | None = None,
        on_status: Callable[[str], None] | None = None,
        name: str = "",
        reconnect_delay: float = 1.5,
        stall_seconds: float = 8.0,
    ) -> None:
        self.url = url
        self.on_frame = on_frame
        self.on_status = on_status
        self.name = name or url
        self.reconnect_delay = reconnect_delay
        self.stall_seconds = stall_seconds
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._latest: np.ndarray | None = None
        self._lock = threading.Lock()
        self._status = "stopped"
        self.frames = 0
        self.last_frame_ts = 0.0

    @property
    def status(self) -> str:
        return self._status

    def latest_frame(self) -> np.ndarray | None:
        with self._lock:
            if self._latest is None:
                return None
            return self._latest.copy()

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name=f"decode-{self.name}", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 2.0) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=timeout)
        self._set_status("stopped")

    def _set_status(self, status: str) -> None:
        self._status = status
        if self.on_status:
            try:
                self.on_status(status)
            except Exception:
                log.exception("Ошибка обработчика статуса потока")

    def _open(self) -> cv2.VideoCapture | None:
        url = self.url
        capture = cv2.VideoCapture(url, cv2.CAP_FFMPEG)
        if not capture.isOpened():
            capture.release()
            capture = cv2.VideoCapture(url)
        if not capture.isOpened():
            capture.release()
            return None
        try:
            capture.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        except Exception:
            pass
        return capture

    def _run(self) -> None:
        delay = self.reconnect_delay
        while not self._stop.is_set():
            self._set_status("connecting")
            capture = self._open()
            if capture is None:
                self._set_status("offline")
                self._stop.wait(delay)
                delay = min(delay * 1.5, 15.0)
                continue
            delay = self.reconnect_delay
            self._set_status("live")
            last_ok = time.time()
            is_file = not str(self.url).lower().startswith(("rtsp://", "http://", "https://"))
            while not self._stop.is_set():
                ok, frame = capture.read()
                if not ok or frame is None:
                    if is_file:
                        capture.set(cv2.CAP_PROP_POS_FRAMES, 0)
                        ok, frame = capture.read()
                        if ok and frame is not None:
                            last_ok = time.time()
                            self.frames += 1
                            self.last_frame_ts = last_ok
                            with self._lock:
                                self._latest = frame
                            if self.on_frame:
                                try:
                                    self.on_frame(frame)
                                except Exception:
                                    log.exception("Ошибка обработчика кадра %s", self.name)
                            time.sleep(0.08)
                            continue
                    if time.time() - last_ok > self.stall_seconds:
                        break
                    time.sleep(0.05)
                    continue
                last_ok = time.time()
                self.frames += 1
                self.last_frame_ts = last_ok
                stored = frame.copy()
                with self._lock:
                    self._latest = stored
                if self.on_frame:
                    try:
                        self.on_frame(stored)
                    except Exception:
                        log.exception("Ошибка обработчика кадра %s", self.name)
                if is_file:
                    time.sleep(0.08)
            capture.release()
            if not self._stop.is_set():
                self._set_status("reconnecting")
                self._stop.wait(self.reconnect_delay)
        self._set_status("stopped")
