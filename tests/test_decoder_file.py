import time
from pathlib import Path

import numpy as np

from nvr.demo import ensure_demo_media
from nvr.recorder.ffmpeg import find_ffmpeg
from nvr.streams.decoder import StreamDecoder


def test_decoder_reads_demo_file(tmp_path):
    media = ensure_demo_media(tmp_path)
    frames = []
    decoder = StreamDecoder(str(media["dvor"]), on_frame=lambda f: frames.append(f.copy()), name="demo")
    decoder.start()
    deadline = time.time() + 8
    while time.time() < deadline and len(frames) < 3:
        time.sleep(0.1)
    decoder.stop()
    assert frames, "декодер не получил кадры из демо-файла"
    frame = frames[0]
    assert isinstance(frame, np.ndarray)
    # двухлинзовый кадр выше, чем шире/равен по вертикали относительно обычного 16:9 после scale 1280x720
    assert frame.shape[0] >= 360
    latest = decoder.latest_frame()
    assert latest is None or latest.size > 0


def test_ffmpeg_available():
    exe = find_ffmpeg()
    assert Path(exe).exists()
