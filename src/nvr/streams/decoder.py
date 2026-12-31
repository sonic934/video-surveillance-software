"""Декодирование RTSP/файла с автопереподключением. Один захват на камеру."""

from __future__ import annotations

import logging
import os
import threading
import time
from collections.abc import Callable

import cv2
import numpy as np

from nvr.mediaio import open_capture

log = logging.getLogger(__name__)

# TCP надёжнее UDP для большинства ONVIF-камер.
os.environ.setdefault(
    "OPENCV_FFMPEG_CAPTURE_OPTIONS",
    "rtsp_transport;tcp|stimeout;2000000|rw_timeout;2000000",
)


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
        self._prefer_software = False
        self._hw_failures = 0
        self._restart_delay = reconnect_delay

    @property
    def status(self) -> str:
        return self._status

    def latest_frame(self) -> np.ndarray | None:
        """Последний кадр. Массив только для чтения: декодер его больше не меняет."""
        with self._lock:
            return self._latest

    def is_alive(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def start(self) -> None:
        if self.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name=f"decode-{self.name}", daemon=True)
        self._thread.start()

    def request_stop(self) -> None:
        self._stop.set()

    def stop(self, timeout: float = 0.4) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=max(0.0, timeout))
        self._set_status("stopped")

    def _set_status(self, status: str) -> None:
        self._status = status
        if self.on_status:
            try:
                self.on_status(status)
            except Exception:
                log.exception("Ошибка обработчика статуса потока")

    def _open(self):
        url = self.url
        live = str(url).lower().startswith(("rtsp://", "http://", "https://"))
        if live and not self._prefer_software:
            capture = _open_hw_capture(url)
            if capture is not None:
                return capture
        capture = open_capture(url)
        if not capture.isOpened():
            capture.release()
            return None
        _limit_capture_waits(capture)
        try:
            capture.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        except Exception:
            pass
        log.info("Поток %s: программное декодирование", self.name)
        return capture

    def _run(self) -> None:
        _set_thread_normal_priority()
        delay = self.reconnect_delay
        while not self._stop.is_set():
            try:
                delay = self._run_session(delay)
            except Exception:
                log.exception("Поток %s: декодер упал, перезапуск через %.1f с", self.name, delay)
                self._set_status("reconnecting")
                self._stop.wait(delay)
                delay = min(delay * 1.5, 15.0)
        self._set_status("stopped")

    def _run_session(self, delay: float) -> float:
        self._set_status("connecting")
        capture = self._open()
        if capture is None:
            self._set_status("offline")
            self._stop.wait(delay)
            return min(delay * 1.5, 15.0)
        self._set_status("live")
        last_ok = time.time()
        live = str(self.url).lower().startswith(("rtsp://", "http://", "https://"))
        is_file = not live
        try:
            while not self._stop.is_set():
                try:
                    ok, frame = capture.read()
                except Exception:
                    log.warning("Поток %s: чтение кадра оборвалось", self.name, exc_info=True)
                    ok, frame = False, None
                if not ok or frame is None:
                    if is_file:
                        capture.set(cv2.CAP_PROP_POS_FRAMES, 0)
                        ok, frame = capture.read()
                        if ok and frame is not None:
                            self._store_frame(frame)
                            time.sleep(0.08)
                            last_ok = time.time()
                            continue
                    if time.time() - last_ok > self.stall_seconds:
                        if not self._prefer_software and live:
                            self._hw_failures += 1
                            if self._hw_failures >= 2:
                                self._prefer_software = True
                                log.warning(
                                    "Поток %s: аппаратный декодер срывается, дальше программный",
                                    self.name,
                                )
                        break
                    time.sleep(0.05)
                    continue
                last_ok = time.time()
                self._store_frame(frame)
                if is_file:
                    time.sleep(0.08)
        finally:
            try:
                capture.release()
            except Exception:
                log.debug("Поток %s: захват уже закрыт", self.name, exc_info=True)
        if not self._stop.is_set():
            self._set_status("reconnecting")
            self._stop.wait(self.reconnect_delay)
        return self.reconnect_delay

    def _store_frame(self, frame: np.ndarray) -> None:
        self.frames += 1
        self.last_frame_ts = time.time()
        stored = frame.copy()
        with self._lock:
            self._latest = stored
        if self.on_frame:
            try:
                self.on_frame(stored)
            except Exception:
                log.exception("Ошибка обработчика кадра %s", self.name)


def _set_thread_normal_priority() -> None:
    if not sys_platform_win():
        return
    try:
        import ctypes

        ctypes.windll.kernel32.SetThreadPriority(ctypes.windll.kernel32.GetCurrentThread(), 0)
    except Exception:
        pass


def _limit_capture_waits(capture) -> None:
    for prop, value in (
        (getattr(cv2, "CAP_PROP_OPEN_TIMEOUT_MSEC", None), 3000),
        (getattr(cv2, "CAP_PROP_READ_TIMEOUT_MSEC", None), 2000),
    ):
        if prop is None:
            continue
        try:
            capture.set(prop, value)
        except Exception:
            pass


def sys_platform_win() -> bool:
    import sys

    return sys.platform == "win32"


class _HwCapture:
    """Обёртка аппаратного декодера PyAV с тем же read(), что у VideoCapture."""

    def __init__(self, container, device: str) -> None:
        self._container = container
        self._frames = container.decode(video=0)
        self.device = device
        self._opened = True
        self._pending = None

    def isOpened(self) -> bool:  # noqa: N802
        return self._opened

    def read(self):
        if not self._opened:
            return False, None
        if self._pending is not None:
            frame = self._pending
            self._pending = None
            return True, frame
        try:
            frame = next(self._frames)
        except StopIteration:
            return False, None
        except Exception as exc:
            log.warning("Аппаратный декодер %s остановился: %s", self.device, exc)
            return False, None
        return True, frame.to_ndarray(format="bgr24")

    def set(self, *_args) -> bool:
        return False

    def release(self) -> None:
        self._opened = False
        try:
            self._container.close()
        except Exception:
            pass


def _open_hw_capture(url: str):
    """d3d11va, затем dxva2. При ошибке вызывающий код открывает программный декодер."""
    try:
        import av
        from av.codec.hwaccel import HWAccel
    except Exception:
        av = None
        HWAccel = None
    options = {"rtsp_transport": "tcp", "stimeout": "2000000", "rw_timeout": "2000000"}
    if av is not None and HWAccel is not None:
        for device in ("d3d11va", "dxva2"):
            container = None
            try:
                hwaccel = HWAccel(device_type=device, allow_software_fallback=False)
                container = av.open(url, options=options, hwaccel=hwaccel, timeout=(3.0, 2.0))
                capture = _HwCapture(container, device)
                ok, frame = capture.read()
                if not ok or frame is None:
                    capture.release()
                    continue
                capture._pending = frame
                log.info("Поток: аппаратное декодирование %s", device)
                return capture
            except Exception as exc:
                log.info("Поток: %s недоступен (%s)", device, exc)
                if container is not None:
                    try:
                        container.close()
                    except Exception:
                        pass
    try:
        params = [
            cv2.CAP_PROP_HW_ACCELERATION,
            cv2.VIDEO_ACCELERATION_D3D11,
        ]
        capture = cv2.VideoCapture(url, cv2.CAP_FFMPEG, params)
        if capture.isOpened():
            accel = capture.get(cv2.CAP_PROP_HW_ACCELERATION)
            if accel and accel != cv2.VIDEO_ACCELERATION_NONE:
                log.info("Поток: OpenCV аппаратное декодирование, режим %s", int(accel))
                _limit_capture_waits(capture)
                try:
                    capture.set(cv2.CAP_PROP_BUFFERSIZE, 1)
                except Exception:
                    pass
                return capture
        capture.release()
    except Exception as exc:
        log.info("Поток: OpenCV hwaccel недоступен (%s)", exc)
    return None
