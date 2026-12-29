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


def test_main_window_tabs_russian(qapp, tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    settings = AppSettings()
    settings.auto_connect = False
    settings.recording.storage_path = str(tmp_path / "archive")
    settings.snapshot_path = str(tmp_path / "snaps")
    window = MainWindow(settings, demo=False)
    titles = [btn.text() for btn in window.tab_buttons]
    assert titles == ["Просмотр", "Архив", "Камеры", "Настройки"]
    window.close()
