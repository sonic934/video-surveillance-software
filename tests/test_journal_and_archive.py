"""Журнал без линии прохода и устойчивое чтение архива."""

from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

from nvr.archive.player import ArchivePlayer, _frame_is_blank
from nvr.archive.timeline import TimelineSegment
from nvr.events import DetectEvent, append_event
from nvr.journal import VisitEvent, append_visit, backfill_from_events, filter_visits, load_visits, parse_local_time
from nvr.recorder.ffmpeg import find_ffmpeg


def test_visit_journal_defaults_on_for_split_channels():
    from nvr.models import SPLIT_TOP_BOTTOM, Camera, channel_visit_enabled

    camera = Camera(split_mode=SPLIT_TOP_BOTTOM)
    assert channel_visit_enabled(camera, 0)
    assert channel_visit_enabled(camera, 1)
    saved = Camera.from_dict({"split_mode": SPLIT_TOP_BOTTOM, "channel_visit_enabled": [False, True]})
    assert not channel_visit_enabled(saved, 0)
    assert channel_visit_enabled(saved, 1)


def test_channel_crop_splits_top_and_bottom():
    import numpy as np

    from nvr.models import SPLIT_TOP_BOTTOM, Camera
    from nvr.streams.crop import crop_frame

    frame = np.zeros((100, 80, 3), dtype=np.uint8)
    frame[:50] = (0, 0, 255)
    frame[50:] = (0, 255, 0)
    camera = Camera(split_mode=SPLIT_TOP_BOTTOM)
    top = crop_frame(frame, camera.channels()[0].crop)
    bottom = crop_frame(frame, camera.channels()[1].crop)
    assert top.shape[0] == 50
    assert bottom.shape[0] == 50
    assert int(top[:, :, 2].mean()) > 200
    assert int(bottom[:, :, 1].mean()) > 200


def test_journal_filter_uses_local_naive_time(tmp_path):
    path = tmp_path / "visits.jsonl"
    append_visit(
        VisitEvent("2026-12-31T18:23:02", "cam", "cam:0", "IP-Camera / верх", "person", "появился", 0.7),
        path,
    )
    rows = filter_visits(
        load_visits(path),
        start=datetime(2026, 12, 31, 0, 0, 0),
        end=datetime(2026, 12, 31, 23, 59, 59),
    )
    assert len(rows) == 1
    assert rows[0].channel_name.endswith("верх")
    aware = parse_local_time("2026-12-31T18:23:02+00:00")
    assert aware is not None and aware.tzinfo is None


def test_backfill_imports_detection_events(tmp_path):
    events = tmp_path / "events.jsonl"
    visits = tmp_path / "visits.jsonl"
    append_event(
        DetectEvent("2026-12-31T18:05:19", "cam", "cam:0", "IP-Camera / верх", "person", 0.66, snapshot=""),
        events,
    )
    append_event(
        DetectEvent("2026-12-31T18:23:15", "cam", "cam:1", "IP-Camera / низ", "vehicle", 0.55),
        events,
    )
    append_event(DetectEvent("2026-12-31T18:00:00", "cam", "cam:0", "верх", "motion", 0.0), events)
    assert backfill_from_events(events, visits) == 2
    assert backfill_from_events(events, visits) == 0
    rows = load_visits(visits)
    assert {item.direction for item in rows} == {"появился", "проехал"}
    assert {item.channel_name for item in rows} == {"IP-Camera / верх", "IP-Camera / низ"}


def test_blank_frame_is_detected():
    white = np.full((40, 60, 3), 255, dtype=np.uint8)
    scene = np.zeros((40, 60, 3), dtype=np.uint8)
    scene[:] = (30, 80, 40)
    assert _frame_is_blank(white)
    assert not _frame_is_blank(scene)


def test_hidden_archive_player_releases_decoder(tmp_path):
    import subprocess

    path = tmp_path / "cam_20261231_140000.mkv"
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
            "2",
            "-pix_fmt",
            "yuv420p",
            str(path),
        ],
        check=True,
    )
    start = datetime(2026, 12, 31, 14, 0, 0)
    segment = TimelineSegment(path, "cam", 0, start, start + timedelta(seconds=2), "continuous")
    player = ArchivePlayer()
    player.set_segments([segment], None)
    assert player.seek(start)
    assert player.read() is not None
    player.close()
    assert player.container is None
    assert player.capture is None
    assert player.seek(start + timedelta(seconds=0.5))
    frame = player.read()
    player.close()
    assert frame is not None
    assert not _frame_is_blank(frame)


def test_archive_player_reads_picture_after_seek(tmp_path):
    import subprocess

    path = tmp_path / "cam_20261231_135700.mkv"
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
            "-c:v",
            "libx265",
            "-pix_fmt",
            "yuv420p",
            str(path),
        ],
        check=True,
    )
    start = datetime(2026, 12, 31, 13, 57, 0)
    segment = TimelineSegment(path, "cam", 0, start, start + timedelta(seconds=3), "continuous")
    player = ArchivePlayer()
    player.set_segments([segment], None)
    assert player.seek(start + timedelta(seconds=1))
    frame = player.read()
    player.close()
    assert frame is not None
    assert frame.shape[0] >= 100
    assert not _frame_is_blank(frame)
    assert float(frame.std()) > 8.0
