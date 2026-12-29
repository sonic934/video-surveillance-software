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


def test_closed_segment_stays_listed_beside_growing_file(tmp_path):
    from nvr.archive.catalog import list_recordings

    folder = tmp_path / "Cam_cam1" / "2026-12-29"
    folder.mkdir(parents=True)
    closed = folder / "cam1_20261229_100000.mkv"
    growing = folder / "cam1_20261229_101000.mkv"
    closed.write_bytes(b"closed-segment")
    growing.write_bytes(b"growing")
    items = list_recordings(tmp_path, camera_id="cam1", date_key="2026-12-29")
    names = [item.path.name for item in items]
    assert closed.name in names
    assert growing.name in names
    assert items[0].ended_at == items[1].started_at


def test_archive_seek_keeps_requested_offset(tmp_path):
    import subprocess

    from nvr.archive.player import ArchivePlayer
    from nvr.archive.timeline import TimelineSegment
    from nvr.recorder.ffmpeg import find_ffmpeg

    path = tmp_path / "cam1_20261229_120000.mkv"
    subprocess.run(
        [
            find_ffmpeg(),
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc=size=160x120:rate=10",
            "-t",
            "4",
            "-pix_fmt",
            "yuv420p",
            str(path),
        ],
        check=True,
    )
    start = datetime(2026, 12, 29, 12, 0, 0)
    segment = TimelineSegment(path, "cam1", None, start, start + timedelta(seconds=4), "continuous")
    player = ArchivePlayer()
    player.set_segments([segment], None)
    target = start + timedelta(seconds=2)
    assert player.seek(target)
    frame = player.read()
    assert frame is not None
    assert player.position >= start + timedelta(seconds=1.5)
    player.close()


def test_seek_across_three_segments_and_auto_advance(tmp_path):
    import subprocess

    from nvr.archive.catalog import list_recordings
    from nvr.archive.player import ArchivePlayer
    from nvr.archive.timeline import load_day_segments, segments_for_channel
    from nvr.recorder.ffmpeg import find_ffmpeg

    folder = tmp_path / "Cam_cam1" / "2026-12-29"
    folder.mkdir(parents=True)
    starts = (
        datetime(2026, 12, 29, 20, 0, 0),
        datetime(2026, 12, 29, 20, 10, 0),
        datetime(2026, 12, 29, 20, 20, 0),
    )
    for start in starts:
        path = folder / f"cam1_{start.strftime('%Y%m%d_%H%M%S')}.mkv"
        subprocess.run(
            [
                find_ffmpeg(),
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-f",
                "lavfi",
                "-i",
                "testsrc=size=160x120:rate=10",
                "-t",
                "3",
                "-pix_fmt",
                "yuv420p",
                str(path),
            ],
            check=True,
        )
    items = list_recordings(tmp_path, camera_id="cam1", date_key="2026-12-29")
    assert len(items) == 3
    for item in items:
        assert item.ended_at is not None
        assert item.ended_at <= item.started_at + timedelta(seconds=4)
    loaded = load_day_segments(tmp_path, datetime(2026, 12, 29))
    segments = segments_for_channel(loaded, "cam1", None, split=False)
    player = ArchivePlayer()
    player.set_segments(segments, None)
    for start in starts[1:]:
        target = start + timedelta(seconds=1)
        assert player.seek(target)
        frame = player.read()
        assert frame is not None
        assert player.segment is not None
        assert player.segment.started_at == start
        assert player.position >= start + timedelta(seconds=0.5)
    player.seek(starts[0] + timedelta(seconds=2.7))
    advanced = False
    for _ in range(12):
        frame = player.read()
        assert frame is not None
        if player.segment is not None and player.segment.started_at == starts[1]:
            advanced = True
            break
    assert advanced
    player.close()


def test_mp4_record_command_is_readable_while_growing():
    from nvr.recorder.ffmpeg import build_record_command

    command = build_record_command("ffmpeg", "rtsp://cam/stream", "out_%Y%m%d_%H%M%S.mp4", 600, "mp4")
    joined = " ".join(command)
    assert "frag_keyframe" in joined
    assert "empty_moov" in joined
    assert "flush_packets=1" in joined
    assert "faststart" not in joined


def test_closed_segment_end_uses_media_duration_not_later_mtime(tmp_path):
    import os
    import subprocess

    from nvr.archive.catalog import list_recordings
    from nvr.recorder.ffmpeg import find_ffmpeg

    start = datetime(2026, 12, 29, 8, 0, 0)
    folder = tmp_path / "Cam_cam1" / "2026-12-29"
    folder.mkdir(parents=True)
    path = folder / "cam1_20261229_080000.mkv"
    subprocess.run(
        [
            find_ffmpeg(),
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc=size=160x120:rate=10",
            "-t",
            "3",
            "-pix_fmt",
            "yuv420p",
            str(path),
        ],
        check=True,
    )
    later = (start + timedelta(minutes=15)).timestamp()
    os.utime(path, (later, later))
    items = list_recordings(tmp_path, camera_id="cam1", date_key="2026-12-29")
    assert len(items) == 1
    assert items[0].ended_at is not None
    assert items[0].ended_at <= start + timedelta(seconds=4)


def test_kind_sidecar_roundtrip(tmp_path):
    video = tmp_path / "cam_20261229_100000.mkv"
    video.write_bytes(b"video")
    assert read_kind(video) == KIND_CONTINUOUS
    write_kind(video, KIND_MOTION)
    assert read_kind(video) == KIND_MOTION
    write_kind(video, KIND_CONTINUOUS)
    assert read_kind(video) == KIND_MOTION
