"""Сторож записи: зависание, обрыв, полночь, квота, сон и восстановление."""

from __future__ import annotations

import os
import subprocess
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from nvr.models import RECORD_CHANNELS, RECORD_WHOLE, SPLIT_TOP_BOTTOM, Camera, RecordingSettings
from nvr.power import ResumeDetector, prevent_sleep, sleep_is_blocked
from nvr.recorder.ffmpeg import build_channel_record_command, build_record_command, find_ffmpeg
from nvr.recorder.gaps import append_gap, close_gap, format_gap_report, load_gaps, RecordingGap
from nvr.recorder.recorder import RecorderService
from nvr.recorder.storage import cleanup_storage
from nvr.recorder.watchdog import HEALTH_OK, file_grew, is_stalled, newest_output, OutputSnapshot
from nvr.winproc import hidden_kwargs


def _clip(path: Path, seconds: float = 4.0) -> Path:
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
            str(seconds),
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


def _wait(predicate, timeout: float, message: str) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return
        time.sleep(0.1)
    raise AssertionError(message)


def _files(root: Path) -> list[Path]:
    return [path for path in root.rglob("*") if path.suffix.lower() in {".mkv", ".mp4"} and path.is_file()]


def test_watchdog_detects_stalled_file(tmp_path):
    path = tmp_path / "seg.mkv"
    path.write_bytes(b"abc")
    first = newest_output([path])
    time.sleep(0.05)
    second = newest_output([path])
    assert not file_grew(first, second)
    path.write_bytes(b"abcdef")
    third = newest_output([path])
    assert file_grew(second, third)
    assert is_stalled(
        started_mono=1.0,
        last_growth_mono=1.0,
        now_mono=30.0,
        stall_seconds=20.0,
        grace_seconds=8.0,
    )
    assert not is_stalled(
        started_mono=1.0,
        last_growth_mono=25.0,
        now_mono=30.0,
        stall_seconds=20.0,
        grace_seconds=8.0,
    )


def test_gap_report_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path / "AppData" / "Roaming"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    path = tmp_path / "gaps.jsonl"
    append_gap(
        RecordingGap(
            started_at="2026-12-29T23:00:00",
            camera_id="cam",
            channel_key="cam:0",
            channel_name="Двор / верх",
            reason="Файл записи перестал расти",
        ),
        path=path,
    )
    closed = close_gap("cam:0", ended_at="2026-12-29T23:00:40", path=path)
    assert closed is not None and closed.recovered
    report = format_gap_report(path=path)
    assert "Двор / верх" in report
    assert "простой 40 с" in report
    assert load_gaps(path=path)[-1].recovered


def test_cleanup_keeps_protected_active_segment(tmp_path):
    old = tmp_path / "cam" / "old.mkv"
    live = tmp_path / "cam" / "live.mkv"
    old.parent.mkdir(parents=True)
    old.write_bytes(b"x" * 800)
    live.write_bytes(b"y" * 800)
    stale = time.time() - 120
    os.utime(old, (stale, stale))
    os.utime(live, (stale, stale))
    deleted = cleanup_storage(
        tmp_path,
        retention_days=0,
        max_archive_gb=900 / (1024 ** 3),
        protected={live},
    )
    assert live.exists()
    assert old in deleted or not old.exists()


def test_record_commands_survive_damaged_hevc_and_stay_playable():
    ffmpeg = find_ffmpeg()
    crop = Camera(split_mode=SPLIT_TOP_BOTTOM).channels()[0].crop
    whole = build_record_command(ffmpeg, "rtsp://cam/stream", "out_%Y%m%d_%H%M%S.mkv", 600, "mkv")
    channel = build_channel_record_command(
        ffmpeg, "rtsp://cam/stream", "out_ch0_%Y%m%d_%H%M%S.mp4", 600, crop, "libx264", "mp4"
    )
    assert "+genpts+igndts+discardcorrupt" in whole and "+genpts+igndts+discardcorrupt" in channel
    assert "-use_wallclock_as_timestamps" in whole and "-use_wallclock_as_timestamps" in channel
    assert "-avoid_negative_ts" in whole and "make_zero" in whole
    assert "ignore_err" in whole and "ignore_err" in channel
    assert "cluster_time_limit=2000" in " ".join(whole)
    assert "frag_keyframe" in " ".join(channel)
    assert "-rw_timeout" not in whole and "-rw_timeout" not in channel


def test_killed_ffmpeg_restarts_and_file_stays_readable(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path / "AppData" / "Roaming"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    source = _clip(tmp_path / "src.mkv", seconds=6)
    storage = tmp_path / "archive"
    camera = Camera(id="cam1", name="Двор", main_rtsp=str(source), recording_mode="continuous")
    settings = RecordingSettings(mode="continuous", storage_path=str(storage), segment_minutes=1, stall_seconds=8)
    service = RecorderService(settings)
    service.start()
    service.sync([camera], settings)
    _wait(lambda: service.jobs["cam1"].recording, 8, "запись не началась")
    _wait(lambda: any(path.stat().st_size > 2000 for path in _files(storage)), 8, "файл записи не появился")
    time.sleep(8.2)
    job = service.jobs["cam1"]
    proc = job.process
    assert proc is not None
    first = next(path for path in _files(storage) if path.stat().st_size > 0)
    proc.kill()
    _wait(lambda: service.jobs["cam1"].recording and service.jobs["cam1"].process is not proc, 12, "запись не перезапустилась")
    _wait(lambda: any(path.stat().st_size > 0 for path in _files(storage)), 8, "после перезапуска нет файла")
    service.shutdown(wait_s=1.5)
    import cv2

    capture = cv2.VideoCapture(str(first))
    ok, frame = capture.read()
    capture.release()
    assert ok and frame is not None, "оборванный сегмент нельзя открыть"


def test_channel_recording_health_becomes_ok(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path / "AppData" / "Roaming"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    source = _clip(tmp_path / "src.mkv")
    storage = tmp_path / "archive"
    camera = Camera(
        id="dual01",
        name="IP-Camera",
        split_mode=SPLIT_TOP_BOTTOM,
        record_layout=RECORD_CHANNELS,
        main_rtsp=str(source),
        recording_mode="continuous",
    )
    settings = RecordingSettings(mode="continuous", storage_path=str(storage), segment_minutes=1)
    service = RecorderService(settings)
    service.start()
    service.sync([camera], settings)
    _wait(
        lambda: service.channel_health("dual01", 0) == HEALTH_OK and service.channel_health("dual01", 1) == HEALTH_OK,
        12,
        f"каналы не пишут: {service.channel_health('dual01', 0)} {service.channel_health('dual01', 1)}",
    )
    assert "идёт" in service.health_summary()
    service.shutdown(wait_s=1.5)


def test_whole_frame_copy_keeps_writing(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path / "AppData" / "Roaming"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    source = _clip(tmp_path / "src.mkv")
    storage = tmp_path / "archive"
    camera = Camera(
        id="whole1",
        name="Камера",
        record_layout=RECORD_WHOLE,
        main_rtsp=str(source),
        recording_mode="continuous",
    )
    settings = RecordingSettings(mode="continuous", storage_path=str(storage), segment_minutes=1)
    service = RecorderService(settings)
    service.start()
    service.sync([camera], settings)
    _wait(lambda: service.channel_health("whole1", 0) == HEALTH_OK, 10, "запись всего кадра не пошла")
    sizes = []
    deadline = time.time() + 3
    while time.time() < deadline:
        files = _files(storage)
        sizes.append(sum(path.stat().st_size for path in files))
        time.sleep(0.4)
    service.shutdown(wait_s=1.5)
    assert sizes[-1] > sizes[0], "файл записи всего кадра не растёт"


def test_midnight_restarts_into_new_day_folder(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path / "AppData" / "Roaming"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    source = _clip(tmp_path / "src.mkv", seconds=8)
    storage = tmp_path / "archive"
    camera = Camera(id="camday", name="Двор", main_rtsp=str(source), recording_mode="continuous")
    settings = RecordingSettings(mode="continuous", storage_path=str(storage), segment_minutes=1)
    service = RecorderService(settings)
    service.start()
    service.sync([camera], settings)
    _wait(lambda: service.jobs["camday"].recording, 8, "запись не началась")
    job = service.jobs["camday"]
    job._output_day = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d")
    job._restart_on_new_day()
    today = datetime.now().strftime("%Y-%m-%d")
    _wait(lambda: job.recording and job._output_day == today, 8, "после полуночи запись не перешла в новую папку")
    service.shutdown(wait_s=1.5)
    assert any(today in str(path) for path in _files(storage))


def test_disk_full_stops_recording_with_error(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path / "AppData" / "Roaming"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    source = _clip(tmp_path / "src.mkv")
    camera = Camera(id="disk1", name="Диск", main_rtsp=str(source), recording_mode="continuous")
    settings = RecordingSettings(mode="continuous", storage_path=str(tmp_path / "archive"), segment_minutes=1)
    monkeypatch.setattr("nvr.recorder.recorder.free_gb", lambda _path: 0.1)
    service = RecorderService(settings)
    service.start()
    service.sync([camera], settings)
    time.sleep(1.2)
    errors = service.recording_errors()
    service.shutdown(wait_s=1.0)
    assert errors, "при нехватке места ошибка записи не показана"
    assert "Диск" in errors[0]


def test_resume_detector_sees_sleep_jump(monkeypatch):
    detector = ResumeDetector()
    detector._wall -= 20
    detector._mono -= 1
    jump = detector.poll()
    assert jump >= 8


def test_prevent_sleep_toggles():
    prevent_sleep(True)
    assert sleep_is_blocked()
    prevent_sleep(False)
    assert not sleep_is_blocked()


def test_local_rtsp_or_file_source_records(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path / "AppData" / "Roaming"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    source = _clip(tmp_path / "src.mkv", seconds=5)
    url = str(source)
    server = None
    port = 18554
    try:
        server = subprocess.Popen(
            [
                find_ffmpeg(),
                "-hide_banner",
                "-loglevel",
                "error",
                "-re",
                "-stream_loop",
                "-1",
                "-i",
                str(source),
                "-c",
                "copy",
                "-f",
                "rtsp",
                "-rtsp_flags",
                "listen",
                f"rtsp://127.0.0.1:{port}/live",
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            **hidden_kwargs(),
        )
        time.sleep(0.8)
        probe_ok = False
        try:
            probe = subprocess.run(
                [
                    find_ffmpeg(),
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-rtsp_transport",
                    "tcp",
                    "-timeout",
                    "2000000",
                    "-i",
                    f"rtsp://127.0.0.1:{port}/live",
                    "-t",
                    "0.3",
                    "-f",
                    "null",
                    "-",
                ],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                timeout=6,
                check=False,
                **hidden_kwargs(),
            )
            probe_ok = probe.returncode == 0
        except (subprocess.TimeoutExpired, OSError):
            probe_ok = False
        if server.poll() is None and probe_ok:
            url = f"rtsp://127.0.0.1:{port}/live"
        else:
            if server.poll() is None:
                server.kill()
            server = None
            url = str(source)
    except OSError:
        server = None
        url = str(source)
    storage = tmp_path / "archive"
    camera = Camera(id="rts1", name="RTSP", main_rtsp=url, recording_mode="continuous")
    settings = RecordingSettings(mode="continuous", storage_path=str(storage), segment_minutes=1)
    service = RecorderService(settings)
    service.start()
    service.sync([camera], settings)
    try:
        _wait(lambda: any(path.stat().st_size > 0 for path in _files(storage)), 12, "локальный источник не записался")
    finally:
        service.shutdown(wait_s=1.5)
        if server is not None and server.poll() is None:
            server.kill()
            server.wait(timeout=3)


@pytest.mark.skipif(os.environ.get("NVR_SOAK") != "1", reason="долгий прогон записи включается в CI отдельно")
def test_recording_soak_survives_restart(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path / "AppData" / "Roaming"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    source = _clip(tmp_path / "src.mkv", seconds=6)
    storage = tmp_path / "archive"
    camera = Camera(id="soak1", name="Soak", main_rtsp=str(source), recording_mode="continuous")
    settings = RecordingSettings(mode="continuous", storage_path=str(storage), segment_minutes=1, stall_seconds=8)
    service = RecorderService(settings)
    service.start()
    service.sync([camera], settings)
    _wait(lambda: service.jobs["soak1"].health == HEALTH_OK, 10, "soak: запись не началась")
    deadline = time.time() + 25
    killed = False
    while time.time() < deadline:
        files = _files(storage)
        assert files, "soak: пропали файлы записи"
        if not killed and time.time() + 15 < deadline:
            proc = service.jobs["soak1"].process
            if proc is not None:
                proc.kill()
                killed = True
        time.sleep(1.0)
    _wait(lambda: service.jobs["soak1"].health == HEALTH_OK, 12, "soak: запись не восстановилась")
    service.shutdown(wait_s=1.5)
    assert any(path.stat().st_size > 0 for path in _files(storage))
