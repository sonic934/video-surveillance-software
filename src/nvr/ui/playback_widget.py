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
from nvr.streams.crop import crop_frame
from nvr.ui.video_widget import VideoWidget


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
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.sliderReleased.connect(self._seek)
        right_layout.addWidget(self.slider)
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

    def _channel_changed(self) -> None:
        key = self.channel_combo.currentData()
        camera = self._current_camera()
        self.current_channel = None
        if camera and key:
            for channel in camera.channels():
                if channel.key == key:
                    self.current_channel = channel
                    break
        self.video.title = self.current_channel.name if self.current_channel else "Архив"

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
        for item in items:
            text = f"{item.started_at.strftime('%H:%M:%S')}  {item.camera_name}  {item.path.name}"
            widget_item = QListWidgetItem(text)
            widget_item.setData(Qt.ItemDataRole.UserRole, str(item.path))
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
        self.capture = cv2.VideoCapture(path)
        if not self.capture.isOpened():
            self.video.status = "Не удалось открыть файл"
            self.video.update()
            return
        frames = int(self.capture.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        self.slider.setRange(0, max(0, frames - 1))
        fps = self.capture.get(cv2.CAP_PROP_FPS) or 15
        self._timer.start(max(20, int(1000 / max(fps, 1))))
        self.playing = True

    def _pause(self) -> None:
        self.playing = not self.playing

    def stop(self) -> None:
        self.playing = False
        self._timer.stop()
        if self.capture:
            self.capture.release()
            self.capture = None

    def _seek(self) -> None:
        if self.capture:
            self.capture.set(cv2.CAP_PROP_POS_FRAMES, self.slider.value())

    def _tick(self) -> None:
        if not self.playing or not self.capture:
            return
        ok, frame = self.capture.read()
        if not ok or frame is None:
            self.stop()
            return
        if self.current_channel is not None:
            frame = crop_frame(frame, self.current_channel.crop)
        self.video.set_frame(frame)
        pos = int(self.capture.get(cv2.CAP_PROP_POS_FRAMES) or 0)
        self.slider.blockSignals(True)
        self.slider.setValue(pos)
        self.slider.blockSignals(False)
