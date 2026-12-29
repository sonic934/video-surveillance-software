import numpy as np

from nvr.mediaio import open_capture, read_image, write_image
from nvr.recorder.ffmpeg import build_record_command, find_ffmpeg
from nvr.winproc import hidden_kwargs


def test_snapshot_roundtrip_in_cyrillic_folder(tmp_path):
    folder = tmp_path / "Даниил" / "снимки"
    frame = np.zeros((24, 32, 3), dtype=np.uint8)
    frame[:, :] = (0, 128, 255)
    path = folder / "Двор_верх.jpg"
    write_image(path, frame)
    loaded = read_image(path)
    assert loaded is not None
    assert loaded.shape[0] == 24
    assert loaded.shape[1] == 32


def test_video_capture_opens_cyrillic_recording(tmp_path):
    import subprocess

    folder = tmp_path / "Даниил" / "архив"
    folder.mkdir(parents=True)
    dest = folder / "сегмент.mkv"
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
            "color=c=red:s=64x48:d=1",
            "-c:v",
            "mpeg4",
            str(dest),
        ],
        check=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        **hidden_kwargs(),
    )
    assert dest.exists() and dest.stat().st_size > 0
    capture = open_capture(str(dest))
    assert capture.isOpened()
    ok, frame = capture.read()
    capture.release()
    assert ok and frame is not None
    command = build_record_command(ffmpeg, "rtsp://cam/stream", str(folder / "cam_%Y%m%d_%H%M%S.mkv"), 600, "mkv")
    assert str(folder) in command[-1]
