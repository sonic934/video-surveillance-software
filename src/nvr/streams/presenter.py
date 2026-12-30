"""Подготовка кадров для плиток вне GUI-потока.

Один декодированный кадр основного потока режется на половины, каждая
уменьшается до размера своей плитки и переводится в QImage здесь.
GUI забирает только последний готовый кадр и рисует его.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass

import cv2
import numpy as np
from PySide6.QtGui import QImage

from nvr.models import CropRect

log = logging.getLogger(__name__)

GRID_FPS = 12.0
ENLARGED_FPS = 25.0
MOTION_INTERVAL = 0.2


@dataclass
class TileTarget:
    key: str
    camera_id: str
    crop: CropRect | None
    quality: str
    width: int
    height: int
    enlarged: bool = False


def fit_size(width: int, height: int, max_width: int, max_height: int) -> tuple[int, int]:
    if width <= 0 or height <= 0:
        return 1, 1
    if max_width <= 1 or max_height <= 1:
        return 1, 1
    scale = min(max_width / width, max_height / height, 1.0)
    return max(1, int(width * scale)), max(1, int(height * scale))


def crop_view(frame: np.ndarray, crop: CropRect | None) -> np.ndarray:
    if crop is None:
        return frame
    height, width = frame.shape[:2]
    x, y, w, h = crop.to_pixels(width, height)
    return frame[y : y + h, x : x + w]


def prepare_tile_frame(frame: np.ndarray, crop: CropRect | None, width: int, height: int) -> np.ndarray:
    """Обрезка, масштаб до плитки и BGR -> RGB. Полный кадр на GUI не попадает."""
    region = crop_view(frame, crop)
    if region is None or region.size == 0:
        return np.zeros((1, 1, 3), dtype=np.uint8)
    out_w, out_h = fit_size(region.shape[1], region.shape[0], width, height)
    if out_w <= 1 or out_h <= 1:
        return np.zeros((1, 1, 3), dtype=np.uint8)
    if (out_w, out_h) != (region.shape[1], region.shape[0]):
        region = cv2.resize(region, (out_w, out_h), interpolation=cv2.INTER_AREA)
    elif not region.flags["C_CONTIGUOUS"]:
        region = np.ascontiguousarray(region)
    if region.ndim == 2:
        return cv2.cvtColor(region, cv2.COLOR_GRAY2RGB)
    return cv2.cvtColor(region, cv2.COLOR_BGR2RGB)


def rgb_to_qimage(frame: np.ndarray) -> QImage:
    rgb = np.ascontiguousarray(frame)
    height, width, _ = rgb.shape
    image = QImage(rgb.data, width, height, 3 * width, QImage.Format.Format_RGB888)
    return image.copy()


class LivePresenter:
    def __init__(self, streams, recorder) -> None:
        self.streams = streams
        self.recorder = recorder
        self._targets: list[TileTarget] = []
        self._frames: dict[str, tuple[int, QImage]] = {}
        self._seen: dict[str, int] = {}
        self._prepared_at: dict[str, float] = {}
        self._source_ids: dict[str, tuple[int, int, int]] = {}
        self._motion_at = 0.0
        self._motion_keys: list[str] = []
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._generation = 0

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="live-presenter", daemon=True)
        self._thread.start()

    def request_stop(self) -> None:
        self._stop.set()

    def stop(self, timeout: float = 0.8) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=max(0.0, timeout))
        self._thread = None

    def set_targets(self, targets: list[TileTarget]) -> None:
        with self._lock:
            self._targets = list(targets)

    def take_image(self, key: str) -> QImage | None:
        with self._lock:
            item = self._frames.get(key)
            if item is None:
                return None
            generation, image = item
            if self._seen.get(key) == generation:
                return None
            self._seen[key] = generation
            return image

    def take_motion(self) -> list[str]:
        with self._lock:
            keys = self._motion_keys
            self._motion_keys = []
            return keys

    def _run(self) -> None:
        _set_thread_normal_priority()
        while not self._stop.is_set():
            started = time.time()
            try:
                self._prepare_once()
                self._motion_once()
            except Exception:
                log.exception("Ошибка подготовки кадров")
            elapsed = time.time() - started
            self._stop.wait(max(0.004, 0.015 - elapsed))

    def _prepare_once(self) -> None:
        with self._lock:
            targets = list(self._targets)
        now = time.time()
        latest: dict[tuple[str, str], np.ndarray | None] = {}
        for target in targets:
            if target.width < 16 or target.height < 16:
                continue
            interval = 1.0 / (ENLARGED_FPS if target.enlarged else GRID_FPS)
            if now - self._prepared_at.get(target.key, 0.0) < interval:
                continue
            cache_key = (target.camera_id, target.quality)
            if cache_key not in latest:
                stream = self.streams.get(target.camera_id)
                frame = None
                if stream is not None:
                    frame = stream.latest_frame(target.quality)
                    if frame is None:
                        frame = stream.latest_frame()
                latest[cache_key] = frame
            frame = latest[cache_key]
            if frame is None:
                continue
            source = (id(frame), target.width, target.height)
            if self._source_ids.get(target.key) == source:
                continue
            prepared = prepare_tile_frame(frame, target.crop, target.width, target.height)
            image = rgb_to_qimage(prepared)
            self._generation += 1
            with self._lock:
                self._frames[target.key] = (self._generation, image)
            self._prepared_at[target.key] = now
            self._source_ids[target.key] = source

    def _motion_once(self) -> None:
        now = time.time()
        if now - self._motion_at < MOTION_INTERVAL:
            return
        self._motion_at = now
        camera_ids = list(getattr(self.streams, "_streams", {}))
        fired: list[str] = []
        for camera_id in camera_ids:
            stream = self.streams.get(camera_id)
            if stream is None:
                continue
            frame = stream.latest_frame("main")
            if frame is None:
                frame = stream.latest_frame("sub")
            if frame is None:
                frame = stream.latest_frame()
            if frame is None:
                continue
            try:
                keys = self.recorder.on_frame(camera_id, frame)
            except Exception:
                log.exception("Детекция камеры %s не удалась", camera_id)
                continue
            for key in keys:
                if key not in fired:
                    fired.append(key)
        if fired:
            with self._lock:
                self._motion_keys.extend(fired)


def _set_thread_normal_priority() -> None:
    import sys

    if sys.platform != "win32":
        return
    try:
        import ctypes

        ctypes.windll.kernel32.SetThreadPriority(ctypes.windll.kernel32.GetCurrentThread(), 0)
    except Exception:
        pass
