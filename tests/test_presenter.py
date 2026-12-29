import numpy as np
import pytest

pytest.importorskip("PySide6")

from nvr.models import SPLIT_TOP_BOTTOM, STREAM_MAIN, Camera
from nvr.streams.presenter import LivePresenter, TileTarget, fit_size, prepare_tile_frame


class _Stream:
    def __init__(self, frame):
        self.frame = frame
        self.reads = 0

    def latest_frame(self, quality=None):
        self.reads += 1
        return self.frame


class _Streams:
    def __init__(self, frame):
        self._streams = {"cam": _Stream(frame)}

    def get(self, camera_id):
        return self._streams.get(camera_id)


class _Recorder:
    def on_frame(self, camera_id, frame):
        return []


def test_split_halves_are_scaled_to_tile_size():
    frame = np.zeros((2880, 2560, 3), dtype=np.uint8)
    frame[:1440] = (0, 0, 255)
    frame[1440:] = (0, 255, 0)
    camera = Camera(id="cam", name="Двор", split_mode=SPLIT_TOP_BOTTOM, channel_streams=[STREAM_MAIN, STREAM_MAIN])
    top, bottom = camera.channels()
    top_rgb = prepare_tile_frame(frame, top.crop, 640, 360)
    bottom_rgb = prepare_tile_frame(frame, bottom.crop, 640, 360)
    assert top_rgb.shape[1] <= 640 and top_rgb.shape[0] <= 360
    assert bottom_rgb.shape[1] <= 640 and bottom_rgb.shape[0] <= 360
    assert top_rgb.shape[0] < 1440 and bottom_rgb.shape[0] < 1440
    # BGR красный верх становится RGB.
    assert tuple(int(v) for v in top_rgb[10, 10]) == (255, 0, 0)
    assert tuple(int(v) for v in bottom_rgb[10, 10]) == (0, 255, 0)


def test_presenter_reads_shared_main_frame_once_for_both_halves():
    frame = np.zeros((2880, 2560, 3), dtype=np.uint8)
    streams = _Streams(frame)
    presenter = LivePresenter(streams, _Recorder())
    camera = Camera(id="cam", name="Двор", split_mode=SPLIT_TOP_BOTTOM, channel_streams=[STREAM_MAIN, STREAM_MAIN])
    top, bottom = camera.channels()
    presenter.set_targets(
        [
            TileTarget("cam:0", "cam", top.crop, STREAM_MAIN, 640, 360),
            TileTarget("cam:1", "cam", bottom.crop, STREAM_MAIN, 640, 360),
        ]
    )
    presenter._prepare_once()
    assert streams.get("cam").reads == 1
    top_image = presenter.take_image("cam:0")
    bottom_image = presenter.take_image("cam:1")
    assert top_image is not None and bottom_image is not None
    assert top_image.width() <= 640 and top_image.height() <= 360
    assert bottom_image.width() <= 640 and bottom_image.height() <= 360
    assert presenter.take_image("cam:0") is None


def test_fit_size_never_returns_full_frame_without_tile():
    assert fit_size(2560, 1440, 1, 1) == (1, 1)
