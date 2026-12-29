"""Архив: выбор камеры, даты и файла, воспроизведение с обрезкой канала."""

from __future__ import annotations

from pathlib import Path

import cv2
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSlider,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from nvr.archive.catalog import list_dates, list_recordings
from nvr.models import Camera, VirtualChannel
from nvr.mediaio import open_capture
from nvr.streams.crop import crop_frame
from nvr.ui.video_widget import VideoWidget


def _channel_label(camera: Camera | None, channel_index: int | None) -> str:
    if channel_index is None:
        return "весь кадр" if camera and len(camera.channels()) > 1 else ""
    if camera is None:
        return f"канал {channel_index + 1}"
    for channel in camera.channels():
        if channel.index == channel_index:
            return channel.name
    return f"канал {channel_index + 1}"


def recording_list_label(camera: Camera | None, camera_name: str, channel_index: int | None) -> str:
    """Подпись записи: «IP-Camera / верх», без повторного имени камеры."""
    name = camera.name if camera is not None else camera_name
    if channel_index is None:
        if camera is not None and len(camera.channels()) > 1:
            return f"{name} / весь кадр"
        return name
    channel_name = _channel_label(camera, channel_index)
    prefix = f"{name} / "
    if channel_name == name or channel_name.startswith(prefix):
        return channel_name
    return f"{prefix}{channel_name}"


def preferred_channel_index(channel_indexes: list[int | None]) -> int | None:
    """Канал, который стоит выбрать, если записей всего кадра нет."""
    indexes = sorted({index for index in channel_indexes if index is not None})
    if not indexes:
        return None
    return indexes[0]


def _format_clock(seconds: float) -> str:
    total = max(0, int(seconds))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours:d}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def _format_duration(seconds: float) -> str:
    total = max(0, int(seconds))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours} ч {minutes} мин"
    if minutes:
        return f"{minutes} мин {secs} с"
    return f"{secs} с"


class PlaybackWidget(QWidget):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.storage = Path.home()
        self.cameras: list[Camera] = []
        self.capture: cv2.VideoCapture | None = None
        self.playing = False
        self.current_channel: VirtualChannel | None = None
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)

        root = QHBoxLayout(self)
        splitter = QSplitter()
        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.addWidget(QLabel("Камера"))
        self.camera_combo = QComboBox()
        self.camera_combo.currentIndexChanged.connect(self._reload_dates)
        left_layout.addWidget(self.camera_combo)
        left_layout.addWidget(QLabel("Канал"))
        self.channel_combo = QComboBox()
        self.channel_combo.currentIndexChanged.connect(self._channel_changed)
        left_layout.addWidget(self.channel_combo)
        left_layout.addWidget(QLabel("Дата"))
        self.date_combo = QComboBox()
        self.date_combo.currentIndexChanged.connect(self._reload_files)
        left_layout.addWidget(self.date_combo)
        left_layout.addWidget(QLabel("Записи"))
        self.file_list = QListWidget()
        self.file_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.file_list.itemDoubleClicked.connect(self._play_selected)
        left_layout.addWidget(self.file_list)
        splitter.addWidget(left)

        right = QWidget()
        right_layout = QVBoxLayout(right)
        self.video = VideoWidget("archive")
        self.video.title = "Архив"
        right_layout.addWidget(self.video, 1)
        controls = QHBoxLayout()
        self.btn_play = QPushButton("Воспроизвести")
        self.btn_pause = QPushButton("Пауза")
        self.btn_stop = QPushButton("Стоп")
        self.btn_play.clicked.connect(self._play_selected)
        self.btn_pause.clicked.connect(self._pause)
        self.btn_stop.clicked.connect(self.stop)
        controls.addWidget(self.btn_play)
        controls.addWidget(self.btn_pause)
        controls.addWidget(self.btn_stop)
        right_layout.addLayout(controls)
        seek_row = QHBoxLayout()
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.sliderReleased.connect(self._seek)
        self.slider.valueChanged.connect(self._update_time_label)
        self.time_label = QLabel("00:00 / 00:00")
        self.time_label.setMinimumWidth(110)
        seek_row.addWidget(self.slider, 1)
        seek_row.addWidget(self.time_label)
        right_layout.addLayout(seek_row)
        self._fps = 15.0
        self._frame_count = 0
        self._playing_channel_index: int | None = None
        splitter.addWidget(right)
        splitter.setStretchFactor(1, 1)
        root.addWidget(splitter)

    def set_context(self, cameras: list[Camera], storage: str) -> None:
        self.cameras = cameras
        self.storage = Path(storage)
        self.camera_combo.blockSignals(True)
        self.camera_combo.clear()
        self.camera_combo.addItem("Все камеры", "")
        for camera in cameras:
            self.camera_combo.addItem(camera.name, camera.id)
        self.camera_combo.blockSignals(False)
        self._reload_channels()
        self._reload_dates()

    def _current_camera(self) -> Camera | None:
        camera_id = self.camera_combo.currentData()
        for camera in self.cameras:
            if camera.id == camera_id:
                return camera
        return None

    def _reload_channels(self) -> None:
        self.channel_combo.blockSignals(True)
        self.channel_combo.clear()
        camera = self._current_camera()
        if camera is None:
            self.channel_combo.addItem("Весь кадр", "")
            self.current_channel = None
        else:
            channels = camera.channels()
            if len(channels) > 1:
                self.channel_combo.addItem("Весь кадр", "")
            for channel in channels:
                self.channel_combo.addItem(channel.name, channel.key)
            self.current_channel = channels[0] if len(channels) == 1 else None
        self.channel_combo.blockSignals(False)
        self._sync_title()

    def _select_channel_index(self, index: int) -> bool:
        camera = self._current_camera()
        if camera is None:
            return False
        for channel in camera.channels():
            if channel.index != index:
                continue
            position = self.channel_combo.findData(channel.key)
            if position < 0:
                return False
            self.channel_combo.setCurrentIndex(position)
            return True
        return False

    def _channel_changed(self) -> None:
        key = self.channel_combo.currentData()
        camera = self._current_camera()
        self.current_channel = None
        if camera and key:
            for channel in camera.channels():
                if channel.key == key:
                    self.current_channel = channel
                    break
        self._sync_title()
        self._reload_files()

    def _sync_title(self) -> None:
        if self.current_channel is not None:
            self.video.title = self.current_channel.name
        else:
            camera = self._current_camera()
            self.video.title = camera.name if camera else "Весь кадр"
        self.video.update()

    def _reload_dates(self) -> None:
        self._reload_channels()
        camera_id = self.camera_combo.currentData() or None
        dates = list_dates(self.storage, camera_id=camera_id or None)
        self.date_combo.blockSignals(True)
        self.date_combo.clear()
        if not dates:
            self.date_combo.addItem("Нет записей", "")
        for date_key in dates:
            self.date_combo.addItem(date_key, date_key)
        self.date_combo.blockSignals(False)
        self._reload_files()

    def _reload_files(self) -> None:
        self.file_list.clear()
        camera_id = self.camera_combo.currentData() or None
        date_key = self.date_combo.currentData() or None
        items = list_recordings(self.storage, camera_id=camera_id or None, date_key=date_key or None)
        cameras = {camera.id: camera for camera in self.cameras}
        selected = self.current_channel.index if self.current_channel is not None else None
        camera = self._current_camera()
        if camera_id and selected is not None:
            items = [item for item in items if item.channel_index in (None, selected)]
        elif camera_id and selected is None and camera is not None and len(camera.channels()) > 1:
            whole = [item for item in items if item.channel_index is None]
            if whole:
                items = whole
            else:
                channel_index = preferred_channel_index([item.channel_index for item in items])
                if channel_index is not None and self._select_channel_index(channel_index):
                    return
                items = [item for item in items if item.channel_index is not None]
        for item in items:
            start = item.started_at.strftime("%H:%M:%S")
            end = (item.ended_at or item.started_at).strftime("%H:%M:%S")
            duration = _format_duration(((item.ended_at or item.started_at) - item.started_at).total_seconds())
            item_camera = cameras.get(item.camera_id)
            label = recording_list_label(item_camera, item.camera_name, item.channel_index)
            text = f"{start}–{end}, {duration}  {label}"
            widget_item = QListWidgetItem(text)
            widget_item.setToolTip(text)
            widget_item.setData(Qt.ItemDataRole.UserRole, str(item.path))
            widget_item.setData(Qt.ItemDataRole.UserRole + 1, item.channel_index)
            self.file_list.addItem(widget_item)

    def _play_selected(self) -> None:
        item = self.file_list.currentItem()
        if item is None and self.file_list.count():
            self.file_list.setCurrentRow(0)
            item = self.file_list.currentItem()
        if item is None:
            return
        path = item.data(Qt.ItemDataRole.UserRole)
        self.stop()
        self.capture = open_capture(path)
        if not self.capture.isOpened():
            self.video.status = "Не удалось открыть файл"
            self.video.update()
            return
        frames = int(self.capture.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        self._frame_count = max(0, frames)
        self.slider.setRange(0, max(0, frames - 1))
        self._fps = float(self.capture.get(cv2.CAP_PROP_FPS) or 15) or 15.0
        self._sync_title()
        self._update_time_label()
        self._timer.start(max(20, int(1000 / max(self._fps, 1))))
        self.playing = True
        self._playing_channel_index = item.data(Qt.ItemDataRole.UserRole + 1)

    def _pause(self) -> None:
        self.playing = not self.playing

    def stop(self) -> None:
        self.playing = False
        self._timer.stop()
        if self.capture:
            self.capture.release()
            self.capture = None
        self._update_time_label()

    def _seek(self) -> None:
        if self.capture:
            self.capture.set(cv2.CAP_PROP_POS_FRAMES, self.slider.value())
        self._update_time_label()

    def _update_time_label(self) -> None:
        fps = self._fps or 15.0
        position = self.slider.value() / fps
        duration = self._frame_count / fps if self._frame_count else 0.0
        self.time_label.setText(f"{_format_clock(position)} / {_format_clock(duration)}")

    def _tick(self) -> None:
        if not self.playing or not self.capture:
            return
        ok, frame = self.capture.read()
        if not ok or frame is None:
            self.stop()
            return
        already_cropped = getattr(self, "_playing_channel_index", None) is not None
        if self.current_channel is not None and not already_cropped:
            frame = crop_frame(frame, self.current_channel.crop)
        self.video.set_frame(frame)
        pos = int(self.capture.get(cv2.CAP_PROP_POS_FRAMES) or 0)
        self.slider.blockSignals(True)
        self.slider.setValue(pos)
        self.slider.blockSignals(False)
        self._update_time_label()
