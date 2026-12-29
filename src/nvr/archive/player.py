"""Воспроизведение одной ячейки архива с переходом к следующему файлу."""

from __future__ import annotations

from datetime import datetime, timedelta

import cv2
import numpy as np

from nvr.archive.timeline import TimelineSegment, seek_target
from nvr.mediaio import open_capture
from nvr.models import CropRect
from nvr.streams.crop import crop_frame


class ArchivePlayer:
    def __init__(self) -> None:
        self.segments: list[TimelineSegment] = []
        self.crop: CropRect | None = None
        self.capture: cv2.VideoCapture | None = None
        self.segment: TimelineSegment | None = None
        self.position = datetime.now()
        self.fps = 15.0
        self.last_frame: np.ndarray | None = None

    def set_segments(self, segments: list[TimelineSegment], crop: CropRect | None) -> None:
        self.close()
        self.segments = list(segments)
        self.crop = crop

    def close(self) -> None:
        if self.capture is not None:
            self.capture.release()
        self.capture = None
        self.segment = None

    def seek(self, moment: datetime) -> bool:
        target = seek_target(self.segments, moment)
        if target is None:
            self.close()
            return False
        segment, when = target
        return self._open_at(segment, when)

    def read(self) -> np.ndarray | None:
        if self.capture is None or self.segment is None:
            return self.last_frame
        ok, frame = self.capture.read()
        if not ok or frame is None:
            nxt = self._next_after(self.segment)
            if nxt is None:
                return self.last_frame
            if not self._open_at(nxt, nxt.started_at):
                return self.last_frame
            ok, frame = self.capture.read() if self.capture is not None else (False, None)
            if not ok or frame is None:
                return self.last_frame
        self.position = self._position_from_capture()
        self.last_frame = self._prepare(frame)
        return self.last_frame

    def step(self, direction: int) -> np.ndarray | None:
        if direction >= 0:
            return self.read()
        fps = self.fps or 15.0
        earlier = self.position - timedelta(seconds=1.0 / fps)
        if self.segment and earlier < self.segment.started_at:
            previous = self._previous_before(self.segment)
            if previous is None:
                return self.last_frame
            earlier = previous.ended_at - timedelta(seconds=1.0 / fps)
        if not self.seek(earlier):
            return self.last_frame
        return self.read()

    def _open_at(self, segment: TimelineSegment, moment: datetime) -> bool:
        self.close()
        capture = open_capture(str(segment.path))
        if not capture.isOpened():
            capture.release()
            return False
        self.capture = capture
        self.segment = segment
        self.fps = float(capture.get(cv2.CAP_PROP_FPS) or 15) or 15.0
        offset_ms = max(0.0, (moment - segment.started_at).total_seconds() * 1000.0)
        if offset_ms > 0:
            capture.set(cv2.CAP_PROP_POS_MSEC, offset_ms)
        self.position = moment
        return True

    def _position_from_capture(self) -> datetime:
        if self.capture is None or self.segment is None:
            return self.position
        msec = float(self.capture.get(cv2.CAP_PROP_POS_MSEC) or 0.0)
        if msec > 0:
            return self.segment.started_at + timedelta(milliseconds=msec)
        return self.position + timedelta(seconds=1.0 / (self.fps or 15.0))

    def _prepare(self, frame: np.ndarray) -> np.ndarray:
        if self.segment is not None and self.segment.channel_index is None and self.crop is not None:
            cropped = crop_frame(frame, self.crop)
            if cropped is not None and cropped.size:
                return cropped
        return frame

    def _next_after(self, segment: TimelineSegment) -> TimelineSegment | None:
        for index, item in enumerate(self.segments):
            if item.path == segment.path and index + 1 < len(self.segments):
                return self.segments[index + 1]
        return None

    def _previous_before(self, segment: TimelineSegment) -> TimelineSegment | None:
        for index, item in enumerate(self.segments):
            if item.path == segment.path and index > 0:
                return self.segments[index - 1]
        return None
