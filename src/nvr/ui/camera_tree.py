"""Дерево камер: двухлинзовая камера раскрывается в виртуальные каналы."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QTreeWidget, QTreeWidgetItem

from nvr.models import SPLIT_NONE, Camera


def _dot_icon(online: bool) -> QIcon:
    pix = QPixmap(12, 12)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setBrush(QColor("#3ddc84") if online else QColor("#ff5a67"))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.drawEllipse(1, 1, 10, 10)
    painter.end()
    return QIcon(pix)


def _cam_icon() -> QIcon:
    pix = QPixmap(14, 14)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setBrush(QColor("#22d3ee"))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.drawRoundedRect(1, 3, 12, 8, 2, 2)
    painter.end()
    return QIcon(pix)


class CameraTree(QTreeWidget):
    channelSelected = Signal(str)
    cameraSelected = Signal(str)
    channelActivated = Signal(str)
    contextMenuRequested = Signal(str, str, str, object)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setHeaderHidden(True)
        self.setRootIsDecorated(True)
        self.setIndentation(14)
        self.itemSelectionChanged.connect(self._on_select)
        self.itemDoubleClicked.connect(self._on_double)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._on_context)
        self._status: dict[str, str] = {}

    def set_cameras(self, cameras: list[Camera], selected_key: str = "") -> None:
        self.blockSignals(True)
        self.clear()
        selected_item = None
        for camera in cameras:
            online = self._status.get(camera.id) in ("live", "connecting", "reconnecting")
            channels = camera.channels()
            live = online or self._status.get(camera.id) == "live"
            if camera.split_mode != SPLIT_NONE and len(channels) > 1:
                parent = QTreeWidgetItem([camera.name])
                parent.setIcon(0, _cam_icon())
                parent.setData(0, Qt.ItemDataRole.UserRole, ("camera", camera.id, channels[0].key))
                self.addTopLevelItem(parent)
                parent.setExpanded(True)
                for channel in channels:
                    child = QTreeWidgetItem([channel.name])
                    child.setIcon(0, _dot_icon(live))
                    child.setData(0, Qt.ItemDataRole.UserRole, ("channel", camera.id, channel.key))
                    parent.addChild(child)
                    if channel.key == selected_key:
                        selected_item = child
            else:
                item = QTreeWidgetItem([camera.name])
                item.setIcon(0, _dot_icon(live))
                item.setData(0, Qt.ItemDataRole.UserRole, ("channel", camera.id, channels[0].key if channels else ""))
                self.addTopLevelItem(item)
                if channels and channels[0].key == selected_key:
                    selected_item = item
        if selected_item:
            self.setCurrentItem(selected_item)
        self.blockSignals(False)

    def set_status(self, camera_id: str, status: str) -> None:
        self._status[camera_id] = status

    def _on_select(self) -> None:
        items = self.selectedItems()
        if not items:
            return
        data = items[0].data(0, Qt.ItemDataRole.UserRole)
        if not data:
            return
        kind, camera_id, channel_key = data
        self.cameraSelected.emit(camera_id)
        if channel_key:
            self.channelSelected.emit(channel_key)

    def _on_double(self, item: QTreeWidgetItem, _column: int) -> None:
        data = item.data(0, Qt.ItemDataRole.UserRole)
        if not data:
            return
        _kind, _camera_id, channel_key = data
        if channel_key:
            self.channelActivated.emit(channel_key)

    def _on_context(self, pos) -> None:
        item = self.itemAt(pos)
        if item is None:
            return
        data = item.data(0, Qt.ItemDataRole.UserRole)
        if not data:
            return
        kind, camera_id, channel_key = data
        self.setCurrentItem(item)
        self.contextMenuRequested.emit(kind, camera_id, channel_key or "", self.viewport().mapToGlobal(pos))
