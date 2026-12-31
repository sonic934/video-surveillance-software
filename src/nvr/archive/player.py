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
        self.container = None
        self.stream = None
        self._decoder = None
        self._seek_until: float | None = None
        self._time_origin: float | None = None
        self._need_keyframe = False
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
        if self.container is not None:
            try:
                self.container.close()
            except Exception:
                pass
        self.container = None
        self.stream = None
        self._decoder = None
        self._seek_until = None
        self._time_origin = None
        self._need_keyframe = False
        self.segment = None

    def seek(self, moment: datetime) -> bool:
        target = seek_target(self.segments, moment)
        if target is None:
            self.close()
            return False
        segment, when = target
        if self._open_at(segment, when):
            return True
        # Открытый или ещё нечитаемый сегмент не должен прятать уже закрытые записи.
        for item in self.segments:
            if item.path == segment.path or item.ended_at <= moment:
                continue
            if self._open_at(item, max(moment, item.started_at)):
                return True
        for item in reversed(self.segments):
            if item.path != segment.path and self._open_at(item, item.started_at):
                return True
        return False

    def read(self) -> np.ndarray | None:
        if self.container is not None:
            return self._read_av()
        if self.capture is None or self.segment is None:
            return self.last_frame
        ok, frame = self.capture.read()
        if not ok or frame is None:
            nxt = self._next_after(self.segment)
            if nxt is None:
                return self.last_frame
            if not self._open_at(nxt, nxt.started_at):
                return self.last_frame
            return self.read()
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
        if self._open_av(segment, moment):
            return True
        capture = open_capture(str(segment.path))
        if not capture.isOpened():
            capture.release()
            return False
        self.capture = capture
        self.segment = segment
        self.fps = float(capture.get(cv2.CAP_PROP_FPS) or 15) or 15.0
        duration = self._capture_duration(capture)
        offset = max(0.0, (moment - segment.started_at).total_seconds())
        if duration is not None and offset >= max(0.0, duration - 0.05):
            capture.release()
            self.capture = None
            self.segment = None
            return False
        if duration is not None:
            offset = min(offset, max(0.0, duration - 0.05))
        # Смещение ставим только после того, как файл открыт и длительность уже известна.
        if offset > 0:
            capture.set(cv2.CAP_PROP_POS_MSEC, offset * 1000.0)
        self.position = segment.started_at + timedelta(seconds=offset)
        return True

    def _open_av(self, segment: TimelineSegment, moment: datetime) -> bool:
        try:
            import av

            container = av.open(str(segment.path), mode="r", timeout=(2.0, 2.0))
            stream = next((item for item in container.streams if item.type == "video"), None)
            if stream is None:
                container.close()
                return False
        except Exception:
            return False
        rate = stream.average_rate or stream.base_rate
        fps = float(rate) if rate else 15.0
        if fps <= 1:
            fps = 15.0
        duration = None
        if stream.duration and stream.time_base:
            duration = float(stream.duration * stream.time_base)
        elif container.duration:
            duration = float(container.duration) / 1_000_000.0
        offset = max(0.0, (moment - segment.started_at).total_seconds())
        if duration is not None and duration > 0 and offset >= max(0.0, duration - 0.05):
            container.close()
            return False
        if duration is not None and duration > 0:
            offset = min(offset, max(0.0, duration - 0.05))
        self.container = container
        self.stream = stream
        self.segment = segment
        self.fps = fps
        self._seek_until = offset if offset > 0.04 else None
        self._time_origin = None
        self._need_keyframe = True
        # Seek только после загрузки контейнера и известной длительности.
        if offset > 0.04 and stream.time_base:
            try:
                timestamp = int(offset / float(stream.time_base))
                container.seek(timestamp, stream=stream, backward=True, any_frame=False)
            except Exception:
                self._seek_until = offset
        self._decoder = container.decode(stream)
        self.position = segment.started_at + timedelta(seconds=offset)
        return True

    def _capture_duration(self, capture: cv2.VideoCapture) -> float | None:
        frames = float(capture.get(cv2.CAP_PROP_FRAME_COUNT) or 0.0)
        fps = float(capture.get(cv2.CAP_PROP_FPS) or 0.0)
        if frames > 1 and fps > 1:
            return frames / fps
        return None

    def _read_av(self) -> np.ndarray | None:
        if self._decoder is None or self.segment is None:
            return self.last_frame
        try:
            skipped = 0
            for frame in self._decoder:
                seconds = self._normalize_seconds(_frame_seconds(frame, self.stream))
                if self._seek_until is not None and seconds is not None and seconds + 0.04 < self._seek_until:
                    skipped += 1
                    # Нельзя бесконечно декодировать на потоке интерфейса, если метка времени не догоняет цель.
                    if skipped < 2500:
                        continue
                if self._need_keyframe and not bool(getattr(frame, "key_frame", False)) and skipped < 12:
                    skipped += 1
                    continue
                self._need_keyframe = False
                self._seek_until = None
                image = frame.to_ndarray(format="bgr24")
                if _frame_is_blank(image) and skipped < 24:
                    skipped += 1
                    self._need_keyframe = True
                    continue
                if seconds is not None:
                    self.position = self.segment.started_at + timedelta(seconds=max(0.0, seconds))
                else:
                    self.position = self.position + timedelta(seconds=1.0 / (self.fps or 15.0))
                self.last_frame = self._prepare(image)
                return self.last_frame
        except Exception:
            return self.last_frame
        nxt = self._next_after(self.segment)
        if nxt is None or not self._open_at(nxt, nxt.started_at):
            return self.last_frame
        return self._read_av()

    def _normalize_seconds(self, seconds: float | None) -> float | None:
        if seconds is None:
            return None
        # Запись с wallclock даёт метки около текущего времени, а не смещение от начала файла.
        if seconds > 24 * 3600:
            if self._time_origin is None:
                self._time_origin = seconds
            return max(0.0, seconds - self._time_origin)
        return seconds

    def _position_from_capture(self) -> datetime:
        if self.capture is None or self.segment is None:
            return self.position
        msec = float(self.capture.get(cv2.CAP_PROP_POS_MSEC) or 0.0)
        if msec > 0:
            reported = self.segment.started_at + timedelta(milliseconds=msec)
            # Неудачный seek часто возвращает 0 и откатывает позицию к началу файла.
            if reported + timedelta(seconds=1) < self.position:
                return self.position
            return reported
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


def _frame_is_blank(frame: np.ndarray) -> bool:
    if frame is None or frame.size == 0:
        return True
    sample = frame[::8, ::8]
    return float(sample.mean()) > 245.0 and float(sample.std()) < 8.0


def _frame_seconds(frame, stream) -> float | None:
    if frame.time is not None:
        return float(frame.time)
    if frame.pts is not None and stream is not None and stream.time_base:
        return float(frame.pts * stream.time_base)
    return None
