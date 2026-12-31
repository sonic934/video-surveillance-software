import subprocess
import time
from pathlib import Path

import numpy as np

from nvr.archive.catalog import list_recordings
from nvr.mediaio import open_capture
from nvr.models import (
    RECORD_CHANNELS,
    RECORD_WHOLE,
    SPLIT_TOP_BOTTOM,
    STREAM_SUB,
    AppSettings,
    Camera,
    RecordingSettings,
    channel_record_mode,
)
from nvr.recorder.ffmpeg import (
    build_channel_record_command,
    build_record_command,
    crop_filter,
    find_ffmpeg,
    select_encode_ffmpeg,
)
from nvr.recorder.recorder import RecordJob, plan_recordings
from nvr.winproc import hidden_kwargs


def _dual_camera(**kwargs) -> Camera:
    data = dict(
        id="dual01",
        name="Двор",
        split_mode=SPLIT_TOP_BOTTOM,
        record_layout=RECORD_CHANNELS,
        channel_names=["Двор — верх", "Двор — низ"],
        main_rtsp="rtsp://cam/main",
        sub_rtsp="rtsp://cam/sub",
        recording_mode="continuous",
    )
    data.update(kwargs)
    return Camera(**data)


def test_plan_records_only_enabled_channels():
    camera = _dual_camera(channel_record_modes=["continuous", "off"], channel_record_streams=["main", "sub"])
    targets = plan_recordings(camera, RecordingSettings(mode="continuous"))
    assert [target.key for target in targets] == ["dual01:0"]
    assert targets[0].encode is True
    assert targets[0].url == "rtsp://cam/main"
    assert targets[0].crop is not None and targets[0].crop.y == 0.0


def test_plan_can_record_bottom_from_substream():
    camera = _dual_camera(channel_record_modes=["off", "continuous"], channel_record_streams=["main", STREAM_SUB])
    targets = plan_recordings(camera, RecordingSettings(mode="off"))
    assert len(targets) == 1
    assert targets[0].channel_index == 1
    assert targets[0].url == "rtsp://cam/sub"
    assert targets[0].crop is not None and targets[0].crop.y == 0.5


def test_whole_frame_plan_copies_without_channel_jobs():
    camera = _dual_camera(record_layout=RECORD_WHOLE)
    targets = plan_recordings(camera, RecordingSettings(mode="continuous"))
    assert len(targets) == 1
    assert targets[0].encode is False
    assert targets[0].channel_index is None
    command = build_record_command("ffmpeg", targets[0].url, "out.mkv", 600, "mkv")
    assert "-c:v" in command and "copy" in command


def test_channel_command_crops_and_encodes():
    camera = _dual_camera()
    crop = camera.channels()[1].crop
    command = build_channel_record_command("ffmpeg", "rtsp://cam/main", "out_ch1.mkv", 600, crop, "libx264", "mkv")
    assert "copy" not in command
    assert "-vf" in command
    assert crop_filter(crop) in command
    assert "libx264" in command
    assert "veryfast" in command
    assert "-rtsp_transport" in command


def test_channel_mode_overrides_camera_mode():
    camera = _dual_camera(recording_mode="continuous", channel_record_modes=["off", "motion"])
    assert channel_record_mode(camera, 0, "continuous") == "off"
    assert channel_record_mode(camera, 1, "continuous") == "motion"


def test_settings_roundtrip_keeps_channel_recording(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    from nvr.config import load_settings, save_settings

    settings = AppSettings()
    settings.cameras.append(
        _dual_camera(channel_record_modes=["off", "continuous"], channel_record_streams=["sub", "main"])
    )
    path = tmp_path / "settings.json"
    save_settings(settings, path)
    loaded = load_settings(path)
    camera = loaded.cameras[0]
    assert camera.record_layout == RECORD_CHANNELS
    assert camera.channel_record_modes == ["off", "continuous"]
    assert camera.channel_record_streams == ["sub", "main"]
    assert camera.channels()[0].name == "Двор — верх"


def _make_stacked_video(path: Path) -> None:
    ffmpeg = find_ffmpeg()
    subprocess.run(
        [
            ffmpeg,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=red:s=64x24:d=2",
            "-f",
            "lavfi",
            "-i",
            "color=c=blue:s=64x24:d=2",
            "-filter_complex",
            "vstack",
            "-c:v",
            "libx264",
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


def _mean_bgr(path: Path) -> tuple[float, float, float, int, int]:
    capture = open_capture(str(path))
    assert capture.isOpened()
    ok, frame = capture.read()
    height = int(capture.get(3) or 0)
    width = int(capture.get(4) or 0)
    capture.release()
    assert ok and frame is not None
    mean = frame.reshape(-1, 3).mean(axis=0)
    return float(mean[0]), float(mean[1]), float(mean[2]), frame.shape[1], frame.shape[0]


def _record_channels(tmp_path: Path, modes: list[str]) -> list[Path]:
    source = tmp_path / "stacked.mkv"
    if not source.exists():
        _make_stacked_video(source)
    storage = tmp_path / "archive"
    camera = _dual_camera(
        main_rtsp=str(source),
        sub_rtsp=str(source),
        channel_record_modes=modes,
    )
    settings = RecordingSettings(mode="continuous", storage_path=str(storage), segment_minutes=1, container="mkv")
    jobs = []
    for target in plan_recordings(camera, settings):
        job = RecordJob(camera, settings, target)
        job.start_continuous_if_needed()
        jobs.append(job)
    time.sleep(2.5)
    for job in jobs:
        job.stop()
    files = sorted(storage.rglob("*.mkv"))
    assert files, "канальная запись не создала файлы"
    return files


def test_motion_on_one_half_starts_only_that_channel(tmp_path):
    source = tmp_path / "stacked.mkv"
    _make_stacked_video(source)
    storage = tmp_path / "archive"
    camera = _dual_camera(
        main_rtsp=str(source),
        sub_rtsp=str(source),
        recording_mode="motion",
        channel_record_modes=["inherit", "inherit"],
    )
    settings = RecordingSettings(mode="motion", storage_path=str(storage), segment_minutes=1, motion_threshold=8, motion_min_area=0.01)
    jobs = [RecordJob(camera, settings, target) for target in plan_recordings(camera, settings)]
    still = np.zeros((48, 64, 3), dtype=np.uint8)
    still[:24] = (0, 0, 255)
    still[24:] = (255, 0, 0)
    moved = still.copy()
    moved[:24, 10:40] = (0, 255, 0)
    for _ in range(3):
        for job in jobs:
            job.on_frame(still)
    for job in jobs:
        job.on_frame(moved)
    time.sleep(1.2)
    recording = {job.target.channel_index: job.recording for job in jobs}
    for job in jobs:
        job.stop()
    assert recording[0] is True
    assert recording[1] is False


def test_record_top_bottom_and_both(tmp_path):
    ffmpeg, encoder = select_encode_ffmpeg()
    assert encoder
    assert Path(ffmpeg).exists() or ffmpeg == "ffmpeg"

    top_dir = tmp_path / "top"
    top_dir.mkdir()
    top_files = _record_channels(top_dir, ["continuous", "off"])
    assert len(top_files) == 1
    assert "_ch0_" in top_files[0].name
    blue, green, red, width, height = _mean_bgr(top_files[0])
    assert height <= 28
    assert red > blue + 40

    bottom_dir = tmp_path / "bottom"
    bottom_dir.mkdir()
    bottom_files = _record_channels(bottom_dir, ["off", "continuous"])
    assert len(bottom_files) == 1
    assert "_ch1_" in bottom_files[0].name
    blue, green, red, width, height = _mean_bgr(bottom_files[0])
    assert height <= 28
    assert blue > red + 40

    both_dir = tmp_path / "both"
    both_dir.mkdir()
    both_files = _record_channels(both_dir, ["continuous", "continuous"])
    names = {path.name for path in both_files}
    assert any("_ch0_" in name for name in names)
    assert any("_ch1_" in name for name in names)
    items = list_recordings(both_dir / "archive")
    assert {item.channel_index for item in items} == {0, 1}
