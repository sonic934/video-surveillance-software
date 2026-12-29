import os

import pytest

pytest.importorskip("PySide6")

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from nvr.models import SPLIT_TOP_BOTTOM, AppSettings, Camera
from nvr.ui.live_grid import LiveGrid
from nvr.ui.main_window import MainWindow


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def test_live_grid_shows_virtual_channels(qapp):
    grid = LiveGrid()
    camera = Camera(id="dvor", name="Двор (2 объектива)", split_mode=SPLIT_TOP_BOTTOM, channel_names=["Двор — верх", "Двор — низ"])
    other = Camera(id="gate", name="Калитка")
    grid.set_layout_size(4)
    grid.set_channels([camera, other])
    assert "dvor:0" in grid.tiles
    assert "dvor:1" in grid.tiles
    assert "gate:0" in grid.tiles
    grid.enlarge("dvor:1")
    assert list(grid.tiles) == ["dvor:1"]
    grid.restore()
    assert len(grid.tiles) == 3


def test_enlarge_fills_video_area(qapp):
    grid = LiveGrid()
    grid.resize(800, 600)
    grid.show()
    camera = Camera(id="dvor", name="Двор", split_mode=SPLIT_TOP_BOTTOM)
    other = Camera(id="gate", name="Калитка")
    grid.set_layout_size(4)
    grid.set_channels([camera, other])
    qapp.processEvents()
    cell = grid.tile("dvor:0")
    assert cell is not None
    assert cell.width() > 300
    assert cell.height() > 200
    grid.enlarge("dvor:1")
    qapp.processEvents()
    tile = grid.tile("dvor:1")
    assert tile is not None
    assert tile.width() >= grid.width() - 16
    assert tile.height() >= grid.height() - 16
    grid.enlarge("dvor:1")
    qapp.processEvents()
    assert "dvor:0" in grid.tiles
    assert grid.tile("dvor:0").width() < grid.width() - 40
    grid.close()


def test_timestamp_overlay_off_by_default(qapp):
    from nvr.ui.video_widget import VideoWidget

    tile = VideoWidget("cam:0")
    assert tile.show_timestamp is False
    settings = AppSettings()
    assert settings.show_tile_timestamp is False


def test_timeline_seek_waits_until_mouse_release(qapp):
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest

    from nvr.ui.playback_widget import TimelineWidget

    timeline = TimelineWidget()
    timeline.resize(800, 160)
    timeline.show()
    qapp.processEvents()
    seen: list[object] = []
    timeline.seekRequested.connect(seen.append)
    QTest.mousePress(timeline, Qt.MouseButton.LeftButton, pos=QPoint(300, 40))
    QTest.mouseMove(timeline, QPoint(420, 40))
    qapp.processEvents()
    assert seen == []
    QTest.mouseRelease(timeline, Qt.MouseButton.LeftButton, pos=QPoint(420, 40))
    qapp.processEvents()
    assert len(seen) == 1
    timeline.close()


def test_camera_dialog_keeps_save_button_reachable(qapp):
    from PySide6.QtWidgets import QDialogButtonBox

    from nvr.ui.camera_dialog import CameraDialog

    dialog = CameraDialog()
    dialog.resize(640, 420)
    dialog.show()
    qapp.processEvents()
    buttons = dialog.findChild(QDialogButtonBox)
    assert buttons is not None
    assert buttons.isVisible()
    assert buttons.geometry().bottom() <= dialog.height()
    dialog.close()


def test_main_window_tabs_russian(qapp, tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    settings = AppSettings()
    settings.auto_connect = False
    settings.recording.storage_path = str(tmp_path / "archive")
    settings.snapshot_path = str(tmp_path / "snaps")
    window = MainWindow(settings, demo=False)
    titles = [btn.text() for btn in window.tab_buttons]
    assert titles == ["Просмотр", "Архив", "Камеры", "Настройки", "Журнал"]
    window.close()
