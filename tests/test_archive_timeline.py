from datetime import datetime, timedelta
from pathlib import Path

from nvr.archive.kinds import KIND_CONTINUOUS, KIND_MOTION, read_kind, write_kind
from nvr.archive.timeline import TimelineSegment, next_segment, seek_target, segment_at


def _seg(name: str, start: datetime, minutes: int, kind: str = KIND_CONTINUOUS) -> TimelineSegment:
    return TimelineSegment(
        path=Path(name),
        camera_id="cam",
        channel_index=0,
        started_at=start,
        ended_at=start + timedelta(minutes=minutes),
        kind=kind,
    )


def test_seek_inside_segment_and_across_gap():
    start = datetime(2026, 12, 29, 10, 0, 0)
    first = _seg("a.mkv", start, 10)
    second = _seg("b.mkv", start + timedelta(minutes=15), 10, KIND_MOTION)
    segments = [first, second]
    inside = start + timedelta(minutes=3)
    assert segment_at(segments, inside) is first
    found, when = seek_target(segments, inside)
    assert found is first and when == inside
    gap = start + timedelta(minutes=12)
    found, when = seek_target(segments, gap)
    assert found is second
    assert when == second.started_at
    assert next_segment(segments, first.ended_at) is second


def test_kind_sidecar_roundtrip(tmp_path):
    video = tmp_path / "cam_20261229_100000.mkv"
    video.write_bytes(b"video")
    assert read_kind(video) == KIND_CONTINUOUS
    write_kind(video, KIND_MOTION)
    assert read_kind(video) == KIND_MOTION
    write_kind(video, KIND_CONTINUOUS)
    assert read_kind(video) == KIND_MOTION
