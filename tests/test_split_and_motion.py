import numpy as np

from nvr.models import SPLIT_CUSTOM, SPLIT_LEFT_RIGHT, SPLIT_TOP_BOTTOM, Camera, CropRect
from nvr.recorder.motion import MotionDetector
from nvr.streams.crop import crop_frame


def _stacked_frame() -> np.ndarray:
    frame = np.zeros((200, 100, 3), dtype=np.uint8)
    frame[:100] = (0, 0, 255)  # верх — красный
    frame[100:] = (0, 255, 0)  # низ — зелёный
    return frame


def test_top_bottom_channels_and_crop():
    camera = Camera(id="cam1", name="Двор", split_mode=SPLIT_TOP_BOTTOM, channel_names=["Верх", "Низ"])
    channels = camera.channels()
    assert len(channels) == 2
    assert channels[0].name == "Верх"
    frame = _stacked_frame()
    top = crop_frame(frame, channels[0].crop)
    bot = crop_frame(frame, channels[1].crop)
    assert top.shape[0] == 100
    assert bot.shape[0] == 100
    assert tuple(top[10, 10]) == (0, 0, 255)
    assert tuple(bot[10, 10]) == (0, 255, 0)


def test_left_right_and_custom():
    camera = Camera(id="cam2", name="Cam", split_mode=SPLIT_LEFT_RIGHT)
    channels = camera.channels()
    assert channels[0].crop.w == 0.5
    camera.split_mode = SPLIT_CUSTOM
    camera.custom_crops = [CropRect(0.1, 0.1, 0.3, 0.3, "A"), CropRect(0.5, 0.5, 0.4, 0.4, "B")]
    channels = camera.channels()
    assert [c.name for c in channels] == ["A", "B"]


def test_motion_on_channel_region_only():
    camera = Camera(id="cam1", name="Двор", split_mode=SPLIT_TOP_BOTTOM)
    top, bot = camera.channels()
    det_top = MotionDetector(threshold=8, min_area=0.01, cooldown=0)
    det_bot = MotionDetector(threshold=8, min_area=0.01, cooldown=0)
    base = _stacked_frame()
    assert det_top.update(base, top.crop) is False
    assert det_bot.update(base, bot.crop) is False
    moved = base.copy()
    moved[:100] = (255, 255, 255)
    # верх изменился, низ нет
    assert det_top.update(moved, top.crop) is True
    assert det_bot.update(moved, bot.crop) is False
