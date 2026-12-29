"""Вкладка «Камеры»: список, добавление, поиск, правка."""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QHeaderView,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from nvr.models import SPLIT_LEFT_RIGHT, SPLIT_NONE, SPLIT_TOP_BOTTOM, Camera
from nvr.ui import strings as S


SPLIT_LABELS = {
    SPLIT_NONE: S.SPLIT_NONE,
    SPLIT_TOP_BOTTOM: S.SPLIT_TOP_BOTTOM,
    SPLIT_LEFT_RIGHT: S.SPLIT_LEFT_RIGHT,
    "custom": S.SPLIT_CUSTOM,
}


class DevicesPage(QWidget):
    addRequested = Signal()
    discoverRequested = Signal()
    editRequested = Signal(str)
    deleteRequested = Signal(str)
    connectRequested = Signal(str)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        buttons = QHBoxLayout()
        self.btn_discover = QPushButton("Найти ONVIF-камеры")
        self.btn_add = QPushButton("+ Добавить")
        self.btn_edit = QPushButton(S.EDIT)
        self.btn_connect = QPushButton(S.CONNECT)
        self.btn_delete = QPushButton(S.DELETE)
        for btn in (self.btn_discover, self.btn_add, self.btn_edit, self.btn_connect, self.btn_delete):
            buttons.addWidget(btn)
        buttons.addStretch(1)
        layout.addLayout(buttons)
        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(
            ["Имя", "Адрес", "Модель", "Основной поток", "PTZ", "Разделение", "Запись"]
        )
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        layout.addWidget(self.table)
        self.btn_add.clicked.connect(self.addRequested.emit)
        self.btn_discover.clicked.connect(self.discoverRequested.emit)
        self.btn_edit.clicked.connect(self._edit)
        self.btn_connect.clicked.connect(self._connect)
        self.btn_delete.clicked.connect(self._delete)
        self._ids: list[str] = []

    def set_editable(self, enabled: bool) -> None:
        for btn in (self.btn_discover, self.btn_add, self.btn_edit, self.btn_connect, self.btn_delete):
            btn.setEnabled(enabled)

    def set_cameras(self, cameras: list[Camera]) -> None:
        self._ids = [c.id for c in cameras]
        self.table.setRowCount(0)
        for camera in cameras:
            row = self.table.rowCount()
            self.table.insertRow(row)
            values = [
                camera.name,
                f"{camera.host}:{camera.port}" if camera.host else "—",
                " ".join(p for p in (camera.manufacturer, camera.model) if p) or "—",
                camera.main_rtsp or "—",
                "да" if camera.ptz_supported else "нет",
                SPLIT_LABELS.get(camera.split_mode, camera.split_mode),
                "каналы" if camera.records_per_channel() else camera.recording_mode,
            ]
            for col, value in enumerate(values):
                self.table.setItem(row, col, QTableWidgetItem(value))

    def _selected_id(self) -> str:
        row = self.table.currentRow()
        if 0 <= row < len(self._ids):
            return self._ids[row]
        return ""

    def _edit(self) -> None:
        camera_id = self._selected_id()
        if camera_id:
            self.editRequested.emit(camera_id)

    def _connect(self) -> None:
        camera_id = self._selected_id()
        if camera_id:
            self.connectRequested.emit(camera_id)

    def _delete(self) -> None:
        camera_id = self._selected_id()
        if camera_id:
            self.deleteRequested.emit(camera_id)
