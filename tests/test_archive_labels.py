import os
from pathlib import Path

import pytest

from nvr.models import SPLIT_TOP_BOTTOM, Camera
from nvr.ui.playback_widget import preferred_channel_index, recording_list_label


def test_channel_recording_label_does_not_repeat_camera_name():
    camera = Camera(id="cam1", name="IP-Camera", split_mode=SPLIT_TOP_BOTTOM)
    assert recording_list_label(camera, camera.name, 0) == "IP-Camera / верх"
    assert recording_list_label(camera, camera.name, 1) == "IP-Camera / низ"
    assert recording_list_label(camera, camera.name, None) == "IP-Camera / весь кадр"


def test_renamed_channel_keeps_camera_prefix():
    camera = Camera(
        id="cam1",
        name="IP-Camera",
        split_mode=SPLIT_TOP_BOTTOM,
        channel_names=["Двор верх", "Двор низ"],
    )
    assert recording_list_label(camera, camera.name, 0) == "IP-Camera / Двор верх"


def test_whole_frame_filter_prefers_recorded_channel():
    assert preferred_channel_index([0]) == 0
    assert preferred_channel_index([1, 0, 1]) == 0
    assert preferred_channel_index([None]) is None


def test_archive_list_selects_channel_when_only_channel_files_exist(tmp_path):
    pytest.importorskip("PySide6")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from nvr.ui.playback_widget import PlaybackWidget

    app = QApplication.instance() or QApplication([])
    camera = Camera(id="abc123", name="IP-Camera", split_mode=SPLIT_TOP_BOTTOM)
    folder = Path(tmp_path) / "IP-Camera_abc123" / "2026-12-29"
    folder.mkdir(parents=True)
    (folder / "abc123_ch0_20261229_191542.mkv").write_bytes(b"top")

    widget = PlaybackWidget()
    widget.set_context([camera], str(tmp_path))
    widget.camera_combo.setCurrentIndex(1)
    widget.date_combo.setCurrentIndex(0)

    assert widget.channel_combo.currentText() == "IP-Camera / верх"
    assert widget.file_list.count() == 1
    assert widget.file_list.item(0).text().endswith("IP-Camera / верх")
    assert "IP-Camera / IP-Camera" not in widget.file_list.item(0).text()
    widget.stop()
    widget.deleteLater()
    app.processEvents()
