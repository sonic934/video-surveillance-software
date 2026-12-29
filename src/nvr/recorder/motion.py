"""Простая детекция движения по разнице кадров. Работает по области канала."""

from __future__ import annotations

import time

import cv2
import numpy as np

from nvr.models import CropRect
from nvr.streams.crop import crop_frame


class MotionDetector:
    def __init__(
        self,
        threshold: float = 12.0,
        min_area: float = 0.012,
        cooldown: float = 0.4,
    ) -> None:
        self.threshold = threshold
        self.min_area = min_area
        self.cooldown = cooldown
        self._prev: np.ndarray | None = None
        self._last_fire = 0.0
        self.last_score = 0.0

    def reset(self) -> None:
        self._prev = None
        self.last_score = 0.0

    def update(self, frame: np.ndarray, crop: CropRect | None = None) -> bool:
        if frame is None or frame.size == 0:
            return False
        region = crop_frame(frame, crop) if crop is not None else frame
        gray = cv2.cvtColor(region, cv2.COLOR_BGR2GRAY) if region.ndim == 3 else region
        gray = cv2.GaussianBlur(gray, (5, 5), 0)
        small = cv2.resize(gray, (160, 90), interpolation=cv2.INTER_AREA)
        if self._prev is None or self._prev.shape != small.shape:
            self._prev = small
            return False
        delta = cv2.absdiff(self._prev, small)
        self._prev = small
        score = float(np.mean(delta))
        self.last_score = score
        changed = float(np.count_nonzero(delta > self.threshold)) / float(delta.size)
        now = time.time()
        if changed >= self.min_area and score >= (self.threshold * 0.25):
            if now - self._last_fire >= self.cooldown:
                self._last_fire = now
                return True
        return False
