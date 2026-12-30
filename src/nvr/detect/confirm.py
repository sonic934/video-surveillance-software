"""Подтверждение тревоги: повтор на соседних кадрах и отсев неподвижных объектов."""

from __future__ import annotations

import time

import cv2
import numpy as np

from nvr.detect.objects import Detection
from nvr.detect.suppress import add_mask
from nvr.detect.tracker import IouTracker, Track


class AlarmConfirmer:
    def __init__(self) -> None:
        self.tracker = IouTracker(iou_threshold=0.35, max_missed=4)
        self._alarmed: set[int] = set()
        self._static_since: dict[int, float] = {}

    def update(
        self,
        channel_key: str,
        detections: list[Detection],
        motion_mask: np.ndarray | None,
        now: float | None = None,
    ) -> list[tuple[Track, Detection]]:
        now = time.time() if now is None else now
        tracks = self.tracker.update(detections)
        live = {track.track_id for track in tracks}
        self._alarmed &= live
        self._static_since = {key: value for key, value in self._static_since.items() if key in live}
        ready: list[tuple[Track, Detection]] = []
        for track in tracks:
            if track.missed:
                continue
            moved = track_moved(track)
            moving_pixels = box_has_motion(track.detection, motion_mask)
            if track.kind == "vehicle" and not moved and not moving_pixels:
                started = self._static_since.setdefault(track.track_id, now)
                if now - started >= 8.0:
                    add_mask(channel_key, track.detection)
                continue
            self._static_since.pop(track.track_id, None)
            if track.kind == "person" and track.detection.confidence < 0.60 and track.hits < 2:
                continue
            if track.kind == "vehicle" and track.hits < 2:
                continue
            if track.track_id in self._alarmed:
                continue
            self._alarmed.add(track.track_id)
            ready.append((track, track.best or track.detection))
        return ready


def track_moved(track: Track, min_shift: float = 0.025) -> bool:
    if len(track.history) < 2:
        return False
    x0, y0 = track.history[0]
    x1, y1 = track.history[-1]
    return ((x1 - x0) ** 2 + (y1 - y0) ** 2) ** 0.5 >= min_shift


def box_has_motion(detection: Detection, mask: np.ndarray | None, min_ratio: float = 0.04) -> bool:
    if mask is None or mask.size == 0:
        return False
    height, width = mask.shape[:2]
    x1 = max(0, min(width - 1, int(detection.x * width)))
    y1 = max(0, min(height - 1, int(detection.y * height)))
    x2 = max(x1 + 1, min(width, int((detection.x + detection.w) * width)))
    y2 = max(y1 + 1, min(height, int((detection.y + detection.h) * height)))
    region = mask[y1:y2, x1:x2]
    if region.size == 0:
        return False
    return float(np.count_nonzero(region)) / float(region.size) >= min_ratio


def motion_mask(previous: np.ndarray | None, frame: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY) if frame.ndim == 3 else frame
    small = cv2.resize(gray, (160, 90), interpolation=cv2.INTER_AREA)
    if previous is None or previous.shape != small.shape:
        return small, np.zeros_like(small)
    delta = cv2.absdiff(previous, small)
    return small, (delta > 14).astype(np.uint8)
