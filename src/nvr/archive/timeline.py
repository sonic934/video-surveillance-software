"""Модель суточной шкалы архива: отрезки, поиск и переход к следующему файлу."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from nvr.archive.catalog import RecordingItem, list_recordings
from nvr.archive.kinds import KIND_ALL, read_kind


@dataclass
class TimelineSegment:
    path: Path
    camera_id: str
    channel_index: int | None
    started_at: datetime
    ended_at: datetime
    kind: str

    def contains(self, moment: datetime) -> bool:
        return self.started_at <= moment < self.ended_at


def load_day_segments(
    storage: Path,
    day: datetime,
    *,
    camera_id: str | None = None,
    channel_index: int | None = None,
    kind: str = KIND_ALL,
    range_start: datetime | None = None,
    range_end: datetime | None = None,
) -> list[TimelineSegment]:
    date_key = day.strftime("%Y-%m-%d")
    items = list_recordings(storage, camera_id=camera_id, date_key=date_key)
    segments: list[TimelineSegment] = []
    for item in items:
        if channel_index is not None and item.channel_index not in (None, channel_index):
            continue
        if channel_index is None and item.channel_index is not None:
            # Для канала без своей записи можно показать файл всего кадра.
            pass
        segment = _segment_from_item(item)
        if kind not in ("", KIND_ALL) and segment.kind != kind:
            continue
        if range_start and segment.ended_at <= range_start:
            continue
        if range_end and segment.started_at >= range_end:
            continue
        segments.append(segment)
    segments.sort(key=lambda item: item.started_at)
    return segments


def segments_for_channel(
    segments: list[TimelineSegment],
    camera_id: str,
    channel_index: int | None,
    *,
    split: bool,
) -> list[TimelineSegment]:
    camera_items = [item for item in segments if item.camera_id == camera_id]
    if not split:
        whole = [item for item in camera_items if item.channel_index is None]
        return whole or camera_items
    own = [item for item in camera_items if item.channel_index == channel_index]
    if own:
        return own
    return [item for item in camera_items if item.channel_index is None]


def segment_at(segments: list[TimelineSegment], moment: datetime) -> TimelineSegment | None:
    for item in segments:
        if item.contains(moment):
            return item
    return None


def next_segment(segments: list[TimelineSegment], moment: datetime) -> TimelineSegment | None:
    later = [item for item in segments if item.started_at >= moment]
    if later:
        return later[0]
    for item in segments:
        if item.ended_at > moment:
            return item
    return None


def seek_target(segments: list[TimelineSegment], moment: datetime) -> tuple[TimelineSegment, datetime] | None:
    """Файл и время для щелчка по шкале. Дырка переводит к следующему отрезку."""
    current = segment_at(segments, moment)
    if current is not None:
        return current, moment
    nxt = next_segment(segments, moment)
    if nxt is None:
        return None
    return nxt, nxt.started_at


def days_with_recordings(storage: Path) -> set[str]:
    return {item.date_key for item in list_recordings(storage)}


def _segment_from_item(item: RecordingItem) -> TimelineSegment:
    ended = item.ended_at or (item.started_at + timedelta(minutes=10))
    if ended <= item.started_at:
        ended = item.started_at + timedelta(seconds=1)
    return TimelineSegment(
        path=item.path,
        camera_id=item.camera_id,
        channel_index=item.channel_index,
        started_at=item.started_at,
        ended_at=ended,
        kind=read_kind(item.path),
    )
