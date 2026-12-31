"""Сетка живого просмотра. Виртуальные каналы занимают отдельные плитки."""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QGridLayout, QSizePolicy, QWidget

from nvr.models import Camera, VirtualChannel
from nvr.ui.video_widget import VideoWidget


class LiveGrid(QWidget):
    channelSelected = Signal(str)
    channelActivated = Signal(str)
    contextMenuRequested = Signal(str, object)
    speakerClicked = Signal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.layout_size = 4
        self.enlarged_key = ""
        self.channels: list[VirtualChannel] = []
        self.tiles: dict[str, VideoWidget] = {}
        self.selected_key = ""
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(4, 4, 4, 4)
        self._grid.setSpacing(4)

    def set_layout_size(self, size: int) -> None:
        if size not in (1, 4, 9, 16):
            size = 4
        if size != self.layout_size:
            self.enlarged_key = ""
        self.layout_size = size
        self._rebuild()

    def set_channels(self, cameras: list[Camera]) -> None:
        channels: list[VirtualChannel] = []
        for camera in cameras:
            if camera.enabled:
                channels.extend(camera.channels())
        self.channels = channels
        if self.selected_key and self.selected_key not in {c.key for c in channels}:
            self.selected_key = channels[0].key if channels else ""
        self._rebuild()

    def enlarge(self, channel_key: str) -> None:
        if self.enlarged_key == channel_key:
            self.enlarged_key = ""
        else:
            self.enlarged_key = channel_key
            self.selected_key = channel_key
        self._rebuild()

    def restore(self) -> None:
        self.enlarged_key = ""
        self._rebuild()

    def visible_channels(self) -> list[VirtualChannel]:
        if self.enlarged_key:
            return [c for c in self.channels if c.key == self.enlarged_key]
        return self.channels[: self.layout_size]

    def tile(self, channel_key: str) -> VideoWidget | None:
        return self.tiles.get(channel_key)

    def _rebuild(self) -> None:
        while self._grid.count():
            item = self._grid.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget is not None:
                widget.setParent(None)
        self.tiles.clear()
        visible = self.visible_channels()
        count = 1 if self.enlarged_key else self.layout_size
        cols = {1: 1, 4: 2, 9: 3, 16: 4}[count if count in (1, 4, 9, 16) else 4]
        if self.enlarged_key:
            cols = 1
            count = 1
        for index in range(count):
            row, col = divmod(index, cols)
            if index < len(visible):
                channel = visible[index]
                tile = VideoWidget(channel.key)
                tile.title = channel.name
                tile.selected = channel.key == self.selected_key
                tile.clicked.connect(self._on_click)
                tile.doubleClicked.connect(self._on_double)
                tile.contextMenuRequested.connect(self.contextMenuRequested.emit)
                tile.speakerClicked.connect(self.speakerClicked.emit)
                self.tiles[channel.key] = tile
                self._grid.addWidget(tile, row, col)
            else:
                placeholder = VideoWidget("")
                placeholder.title = ""
                placeholder.status = "Пусто"
                self._grid.addWidget(placeholder, row, col)
        # Сброс старых stretch: иначе после сетки 2x2 увеличенная плитка
        # остаётся в верхней левой ячейке.
        for i in range(16):
            self._grid.setColumnStretch(i, 0)
            self._grid.setRowStretch(i, 0)
        rows = 1 if self.enlarged_key else cols
        for i in range(cols):
            self._grid.setColumnStretch(i, 1)
        for i in range(rows):
            self._grid.setRowStretch(i, 1)

    def _on_click(self, key: str) -> None:
        self.selected_key = key
        for tile_key, tile in self.tiles.items():
            tile.selected = tile_key == key
            tile.update()
        self.channelSelected.emit(key)

    def _on_double(self, key: str) -> None:
        # Увеличение делает главное окно: сначала меняется сетка, затем поток.
        self.channelActivated.emit(key)
