import os
import subprocess
import time
from pathlib import Path

import pytest

from nvr.models import RECORD_CHANNELS, RECORD_WHOLE, SPLIT_TOP_BOTTOM, Camera, RecordingSettings
from nvr.recorder.ffmpeg import build_channel_record_command, build_record_command, find_ffmpeg
from nvr.recorder.recorder import RecorderService
from nvr.recorder.storage import format_archive_usage
from nvr.ui.video_widget import VideoWidget
from nvr.winproc import hidden_kwargs


def _clip(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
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
            "testsrc=size=320x240:rate=8",
            "-t",
            "3",
            "-pix_fmt",
            "yuv420p",
            str(path),
        ],
        check=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        **hidden_kwargs(),
    )
    return path


def _wait_recording(service: RecorderService, keys: list[str], timeout: float = 8.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if all(service.jobs[key].recording for key in keys):
            return
        time.sleep(0.1)
    states = {key: service.jobs[key].recording for key in keys}
    raise AssertionError(f"запись не началась: {states}")


def test_rtsp_record_commands_use_demuxer_timeout():
    ffmpeg = find_ffmpeg()
    whole = build_record_command(ffmpeg, "rtsp://cam/stream", "out_%Y%m%d_%H%M%S.mkv", 600, "mkv")
    channel = build_channel_record_command(
        ffmpeg,
        "rtsp://cam/stream",
        "out_ch0_%Y%m%d_%H%M%S.mkv",
        600,
        Camera(split_mode=SPLIT_TOP_BOTTOM).channels()[0].crop,
        "libx264",
        "mkv",
    )
    assert "-rw_timeout" not in whole and "-rw_timeout" not in channel
    assert "-timeout" in whole or "-stimeout" in whole
    assert "-timeout" in channel or "-stimeout" in channel


def test_cleanup_keeps_fresh_empty_recording_folder(tmp_path):
    from nvr.recorder.storage import cleanup_storage

    folder = tmp_path / "IP-Camera_dual01" / "2026-12-29"
    folder.mkdir(parents=True)
    cleanup_storage(tmp_path, retention_days=0, max_archive_gb=50)
    assert folder.exists()


def test_archive_usage_shows_megabytes_below_one_gigabyte():
    assert format_archive_usage(0, 50) == "Архив: 0.0 МБ из 50 ГБ"
    assert format_archive_usage(5 * 1024 * 1024, 50) == "Архив: 5.0 МБ из 50 ГБ"
    assert "ГБ" in format_archive_usage(2 * 1024 ** 3, 50)


def test_service_starts_channel_and_whole_recording(tmp_path):
    source = _clip(tmp_path / "src.mkv")
    for layout in (RECORD_CHANNELS, RECORD_WHOLE):
        storage = tmp_path / layout
        camera = Camera(
            id="dual01",
            name="IP-Camera",
            split_mode=SPLIT_TOP_BOTTOM,
            record_layout=layout,
            main_rtsp=str(source),
            sub_rtsp=str(source),
            recording_mode="continuous",
        )
        settings = RecordingSettings(mode="continuous", storage_path=str(storage), segment_minutes=1)
        service = RecorderService(settings)
        service.start()
        service.sync([camera], settings)
        keys = ["dual01:0", "dual01:1"] if layout == RECORD_CHANNELS else ["dual01"]
        _wait_recording(service, keys)
        deadline = time.time() + 6
        files = []
        while time.time() < deadline:
            files = [path for path in storage.rglob("*.mkv") if path.stat().st_size > 0]
            if files:
                break
            time.sleep(0.2)
        service.shutdown(wait_s=1.5)
        assert files, f"нет файлов записи для режима {layout}"


def test_service_starts_motion_recording_after_frame(tmp_path):
    source = _clip(tmp_path / "src.mkv")
    camera = Camera(
        id="mot01",
        name="Движение",
        main_rtsp=str(source),
        sub_rtsp=str(source),
        recording_mode="motion",
    )
    settings = RecordingSettings(mode="motion", storage_path=str(tmp_path / "archive"), segment_minutes=1, smart_detect=False)
    service = RecorderService(settings)
    service.start()
    service.sync([camera], settings)
    import numpy as np

    still = np.zeros((48, 64, 3), dtype=np.uint8)
    moved = still.copy()
    moved[:, 10:40] = (0, 255, 0)
    for _ in range(3):
        service.on_frame(camera.id, still)
    service.on_frame(camera.id, moved)
    _wait_recording(service, ["mot01"])
    service.shutdown(wait_s=1.5)


def test_unreachable_rtsp_sets_visible_recording_error(tmp_path):
    camera = Camera(
        id="camrtsp",
        name="Камера",
        main_rtsp="rtsp://127.0.0.1:1/missing",
        recording_mode="continuous",
    )
    settings = RecordingSettings(mode="continuous", storage_path=str(tmp_path / "archive"), segment_minutes=1)
    service = RecorderService(settings)
    service.start()
    service.sync([camera], settings)
    deadline = time.time() + 12
    errors = []
    while time.time() < deadline:
        errors = service.recording_errors()
        if errors:
            break
        time.sleep(0.2)
    service.shutdown(wait_s=1.5)
    assert errors, "ошибка записи RTSP не попала в состояние сервиса"
    assert "Камера" in errors[0]


def test_rec_badge_stays_visible_with_timestamp_overlay():
    pytest.importorskip("PySide6")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    tile = VideoWidget("dual01:0")
    tile.resize(430, 324)
    tile.title = "IP-Camera / верх"
    tile.host = "10.213.15.55"
    tile.recording = True
    tile.show_timestamp = True
    tile.timestamp = "29.12.2026-23:00:56"
    tile.show()
    app.processEvents()
    image = tile.grab().toImage()
    reds = 0
    for y in range(image.height()):
        for x in range(image.width()):
            color = image.pixelColor(x, y)
            if color.red() > 180 and color.green() < 90 and color.blue() < 110:
                reds += 1
    tile.close()
    assert reds > 40, "индикатор REC скрыт меткой времени"
