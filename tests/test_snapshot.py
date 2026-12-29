import os

import numpy as np
import pytest

pytest.importorskip("PySide6")

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from nvr.models import SPLIT_TOP_BOTTOM, AppSettings, Camera
from nvr.ui.main_window import MainWindow


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


class _FrameStream:
    def __init__(self, frame: np.ndarray) -> None:
        self.frame = frame

    def latest_frame(self, quality: str | None = None) -> np.ndarray:
        return self.frame

    def request_stop(self) -> None:
        return None

    def stop(self, timeout: float = 0.4) -> None:
        return None


def test_take_snapshot_accepts_numpy_frame(qapp, tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "AppData" / "Roaming"))
    settings = AppSettings()
    settings.auto_connect = False
    settings.recording.storage_path = str(tmp_path / "archive")
    settings.snapshot_path = str(tmp_path / "snaps")
    camera = Camera(
        id="dual01",
        name="IP-Camera",
        split_mode=SPLIT_TOP_BOTTOM,
        channel_names=["верх", "низ"],
    )
    settings.cameras = [camera]
    window = MainWindow(settings, demo=False)
    window.selected_channel_key = camera.channels()[0].key
    frame = np.zeros((48, 64, 3), dtype=np.uint8)
    frame[:, :] = (20, 40, 80)
    window.streams._streams[camera.id] = _FrameStream(frame)
    window.take_snapshot()
    saved = list((tmp_path / "snaps").glob("*.jpg"))
    window.close()
    assert saved, "снимок двухлинзового канала не записан"
    assert saved[0].stat().st_size > 0
