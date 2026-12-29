"""Сквозная проверка основных сценариев без Windows: файлы и локальный RTSP."""

from __future__ import annotations

import os
import subprocess
import time
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("PySide6")

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication, QMessageBox

from nvr.archive.export import export_interval
from nvr.archive.player import ArchivePlayer
from nvr.archive.timeline import load_day_segments, segments_for_channel
from nvr.config import load_settings, save_settings
from nvr.mediaio import read_image
from nvr.models import (
    RECORD_CHANNELS,
    SPLIT_TOP_BOTTOM,
    STREAM_MAIN,
    STREAM_SUB,
    AppSettings,
    Camera,
)
from nvr.recorder.ffmpeg import find_ffmpeg
from nvr.recorder.storage import cleanup_storage
from nvr.ui.main_window import MainWindow
from nvr.update import ReleaseInfo


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def _pump(app: QApplication, seconds: float) -> None:
    deadline = time.time() + seconds
    while time.time() < deadline:
        app.processEvents()
        time.sleep(0.02)


def _wait(app: QApplication, predicate, timeout: float, message: str) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        app.processEvents()
        if predicate():
            return
        time.sleep(0.05)
    raise AssertionError(message)


def _ffmpeg(args: list[str]) -> None:
    subprocess.run(
        [find_ffmpeg(), "-y", "-hide_banner", "-loglevel", "error", *args],
        check=True,
    )


def _dual_clip(path: Path, seconds: float = 2.0) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    _ffmpeg(
        [
            "-f",
            "lavfi",
            "-i",
            f"color=c=red:s=2560x1440:r=8:d={seconds}",
            "-f",
            "lavfi",
            "-i",
            f"color=c=blue:s=2560x1440:r=8:d={seconds}",
            "-filter_complex",
            "vstack",
            "-pix_fmt",
            "yuv420p",
            str(path),
        ]
    )
    return path


def _motion_clip(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    _ffmpeg(
        [
            "-f",
            "lavfi",
            "-i",
            "testsrc=size=320x240:rate=8:duration=3",
            "-pix_fmt",
            "yuv420p",
            str(path),
        ]
    )
    return path


def _window(tmp_path: Path, monkeypatch, cameras: list[Camera] | None = None) -> MainWindow:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "AppData" / "Roaming"))
    monkeypatch.setattr(QMessageBox, "information", lambda *args, **kwargs: QMessageBox.StandardButton.Ok)
    monkeypatch.setattr(QMessageBox, "warning", lambda *args, **kwargs: QMessageBox.StandardButton.Ok)
    settings = AppSettings()
    settings.auto_connect = True
    settings.check_updates = False
    settings.recording.mode = "off"
    settings.recording.storage_path = str(tmp_path / "архив записей")
    settings.snapshot_path = str(tmp_path / "снимки камер")
    settings.cameras = list(cameras or [])
    window = MainWindow(settings, demo=False)
    window.show()
    window.start_runtime()
    return window


def test_settings_load_missing_keys_and_cyrillic_roundtrip(tmp_path):
    path = tmp_path / "настройки.json"
    path.write_text('{"cameras":[{"name":"Двор","host":"10.0.0.8"}],"layout":9}', encoding="utf-8")
    loaded = load_settings(path)
    assert loaded.layout == 9
    assert loaded.auto_connect is True
    assert loaded.raise_process_priority is False
    assert loaded.recording.max_archive_gb == 50
    assert loaded.cameras[0].name == "Двор"
    loaded.snapshot_path = str(tmp_path / "снимки")
    loaded.recording.storage_path = str(tmp_path / "архив")
    save_settings(loaded, path)
    again = load_settings(path)
    assert again.cameras[0].host == "10.0.0.8"
    assert again.snapshot_path.endswith("снимки")


def test_live_archive_record_and_shutdown(qapp, tmp_path, monkeypatch):
    dual = _dual_clip(tmp_path / "поток" / "dual.mkv")
    motion = _motion_clip(tmp_path / "поток" / "motion.mkv")
    camera = Camera(
        id="dual01",
        name="Двор",
        host="",
        split_mode=SPLIT_TOP_BOTTOM,
        channel_names=["Двор верх", "Двор низ"],
        main_rtsp=str(dual),
        sub_rtsp=str(dual),
        record_layout=RECORD_CHANNELS,
    )
    window = _window(tmp_path, monkeypatch)
    window._finish_add_camera(camera)
    assert window.settings.cameras[0].id == "dual01"
    assert set(window.grid.tiles) >= {"dual01:0", "dual01:1"}

    for size in (1, 4, 9, 16):
        window._set_layout(size)
        assert window.grid.layout_size == size
        assert len(window.grid.tiles) == min(size, 2) or len(window.grid.tiles) == size
    window._set_layout(4)

    _wait(
        qapp,
        lambda: window.streams.get("dual01") is not None
        and window.streams.get("dual01").latest_frame() is not None,
        12,
        "живой поток двухлинзовой камеры не открылся",
    )
    frame = window.streams.get("dual01").latest_frame()
    assert frame is not None
    assert frame.shape[0] >= 2800 and frame.shape[1] >= 2500

    window._set_channel_stream(camera, [0], STREAM_MAIN)
    window._set_channel_stream(camera, [1], STREAM_SUB)
    assert camera.channel_streams[0] == STREAM_MAIN
    assert camera.channel_streams[1] == STREAM_SUB
    _pump(qapp, 1.0)

    camera.channel_names[0] = "Верхний объектив"
    window._refresh_all()
    assert window.channel_by_key("dual01:0")[1].name == "Верхний объектив"

    window._toggle_enlarge("dual01:1")
    assert window.grid.enlarged_key == "dual01:1"
    assert list(window.grid.tiles) == ["dual01:1"]
    event = QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier)
    window.keyPressEvent(event)
    assert window.grid.enlarged_key == ""

    window.selected_channel_key = "dual01:0"
    _wait(qapp, lambda: window.streams.get("dual01").latest_frame() is not None, 8, "нет кадра для снимка")
    window.take_snapshot()
    top_shots = list(Path(window.settings.snapshot_path).glob("*.jpg"))
    assert top_shots, "снимок верхнего канала не записан"
    top = read_image(top_shots[0])
    assert top is not None and top.shape[0] < frame.shape[0]
    window.selected_channel_key = "dual01:1"
    window.take_snapshot()
    assert len(list(Path(window.settings.snapshot_path).glob("*.jpg"))) >= 2

    window.settings.recording.mode = "continuous"
    window.recorder.force_stop = False
    window.recorder.sync(window.settings.cameras, window.settings.recording)
    _wait(
        qapp,
        lambda: window.recorder.channel_is_recording("dual01", 0) and window.recorder.channel_is_recording("dual01", 1),
        12,
        "запись каналов не началась",
    )
    from nvr.archive.catalog import list_recordings

    _wait(
        qapp,
        lambda: any(item.size_bytes > 0 for item in list_recordings(Path(window.settings.recording.storage_path))),
        16,
        "файл записи так и не появился на диске",
    )
    window._show_tab(1)
    window.playback.search()
    listed = [seg for cell in window.playback.cells for seg in cell["segments"]]
    assert listed, "архив не видит сегмент, пока запись ещё идёт"
    assert window.recorder.is_recording("dual01"), "запись остановилась до поиска по архиву"
    window.playback.seek(listed[0].started_at)
    window.playback.take_snapshot()
    assert list(Path(window.playback.snapshot_dir).glob("архив_*.jpg")) or list(
        Path(window.settings.snapshot_path).glob("*.jpg")
    )

    window.toggle_record()
    _wait(qapp, lambda: not window.recorder.is_recording("dual01"), 6, "запись не остановилась")

    motion_cam = Camera(
        id="mot01",
        name="Движение",
        host="",
        main_rtsp=str(motion),
        sub_rtsp=str(motion),
        recording_mode="motion",
    )
    window.settings.recording.mode = "motion"
    window.settings.recording.smart_detect = False
    window.recorder.settings.smart_detect = False
    window._finish_add_camera(motion_cam)
    _wait(qapp, lambda: window.streams.get("mot01") is not None and window.streams.get("mot01").latest_frame() is not None, 10, "поток движения не открылся")
    _wait(
        qapp,
        lambda: window.recorder.is_recording("mot01"),
        12,
        "запись по движению не началась",
    )

    window.settings_page.quota.setValue(12)
    window.settings_page.storage.setText(window.settings.recording.storage_path)
    window.settings_page.snapshots.setText(window.settings.snapshot_path)
    window.save_settings_page()
    saved = load_settings()
    assert saved.recording.max_archive_gb == 12

    started = time.time()
    window.close()
    assert time.time() - started < 3.0, "закрытие окна заняло больше 3 секунд"


def test_archive_playback_seek_sync_speed_export(qapp, tmp_path, monkeypatch):
    folder = tmp_path / "Cam_cam1" / "2026-12-29"
    folder.mkdir(parents=True)
    starts = (
        datetime(2026, 12, 29, 11, 0, 0),
        datetime(2026, 12, 29, 11, 10, 0),
        datetime(2026, 12, 29, 11, 20, 0),
    )
    for start in starts:
        _ffmpeg(
            [
                "-f",
                "lavfi",
                "-i",
                "testsrc=size=160x120:rate=10",
                "-t",
                "3",
                "-pix_fmt",
                "yuv420p",
                str(folder / f"cam1_{start.strftime('%Y%m%d_%H%M%S')}.mkv"),
            ]
        )
    camera = Camera(id="cam1", name="Калитка", host="")
    window = _window(tmp_path, monkeypatch, [camera])
    window.settings.recording.storage_path = str(tmp_path)
    window._show_tab(1)
    playback = window.playback
    playback.set_context([camera], str(tmp_path))
    playback.grid_box.setCurrentIndex(playback.grid_box.findData(4))
    assert playback.layout_size == 4
    playback.search()
    assert playback.cells
    assert len(playback.cells[0]["segments"]) == 3

    playback.seek(starts[1] + timedelta(seconds=1))
    player: ArchivePlayer = playback.cells[0]["player"]
    assert player.segment is not None
    assert player.segment.started_at == starts[1]
    assert player.last_frame is not None

    playback.timeline.resize(800, 120)
    playback.timeline.day = datetime(2026, 12, 29)
    playback.timeline._seek_at(400)
    assert playback.playhead.date() == starts[0].date()

    playback.sync = True
    playback.speed_box.setCurrentIndex(playback.speed_box.findData(2.0))
    assert playback.speed == 2.0
    assert playback.speed_box.findData(16.0) >= 0
    playback.toggle_play()
    _pump(qapp, 0.6)
    playback.toggle_play()
    assert playback.playing is False

    dest = tmp_path / "экспорт" / "clip.mkv"
    export_interval(playback.cells[0]["segments"], starts[0], starts[0] + timedelta(seconds=2), dest)
    assert dest.exists() and dest.stat().st_size > 0
    window.close()


def test_quota_deletes_oldest(tmp_path):
    old = tmp_path / "cam" / "2026-01-01" / "cam_20260101_000000.mkv"
    new = tmp_path / "cam" / "2026-01-02" / "cam_20260102_000000.mkv"
    old.parent.mkdir(parents=True)
    new.parent.mkdir(parents=True)
    old.write_bytes(b"a" * 800_000)
    new.write_bytes(b"b" * 800_000)
    past = time.time() - 120
    os.utime(old, (past, past))
    os.utime(new, (past, past))
    deleted = cleanup_storage(tmp_path, retention_days=0, max_archive_gb=0.001, emergency_free_gb=0)
    assert old in deleted or not old.exists()
    assert new.exists()


def test_update_check_uses_mock(monkeypatch):
    from nvr.ui import update_dialog

    release = ReleaseInfo(
        version="9.9.9",
        tag="v9.9.9",
        notes="тест",
        exe_url="https://example.test/OnvifNvr-Setup-9.9.9.exe",
        sha256_url="https://example.test/OnvifNvr-Setup-9.9.9.exe.sha256",
        html_url="https://example.test",
        asset_name="OnvifNvr-Setup-9.9.9.exe",
    )
    monkeypatch.setattr(update_dialog, "fetch_latest_release", lambda: release)
    worker = update_dialog.CheckWorker()
    found = []
    worker.found.connect(found.append)
    worker.run()
    assert found and found[0].version == "9.9.9"


def test_local_rtsp_opens_when_ffmpeg_listen_works(tmp_path):
    import shutil

    mediamtx = shutil.which("mediamtx")
    if not mediamtx:
        pytest.skip("mediamtx не установлен")
    clip = _dual_clip(tmp_path / "rtsp.mkv", seconds=1.0)
    config = tmp_path / "mediamtx.yml"
    config.write_text("rtspAddress: :18554\npaths:\n  dual:\n    source: publisher\n", encoding="utf-8")
    server = subprocess.Popen([mediamtx, str(config)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    publisher = None
    try:
        time.sleep(0.4)
        publisher = subprocess.Popen(
            [
                find_ffmpeg(),
                "-hide_banner",
                "-loglevel",
                "error",
                "-re",
                "-stream_loop",
                "-1",
                "-i",
                str(clip),
                "-c",
                "copy",
                "-f",
                "rtsp",
                "-rtsp_transport",
                "tcp",
                "rtsp://127.0.0.1:18554/dual",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        time.sleep(0.8)
        from nvr.streams.decoder import StreamDecoder

        decoder = StreamDecoder("rtsp://127.0.0.1:18554/dual", name="rtsp")
        decoder.start()
        deadline = time.time() + 20
        frame = None
        while time.time() < deadline:
            frame = decoder.latest_frame()
            if frame is not None:
                break
            time.sleep(0.1)
        decoder.stop(timeout=1.0)
        assert frame is not None, "локальный RTSP не отдал кадр"
        assert isinstance(frame, np.ndarray)
        assert frame.shape[0] >= 2800
    finally:
        if publisher is not None:
            publisher.kill()
            publisher.wait(timeout=2)
        server.kill()
        server.wait(timeout=2)
