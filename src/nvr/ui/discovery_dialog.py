"""Поиск ONVIF-камер в локальной сети."""

from __future__ import annotations

from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from nvr.models import Camera, DiscoveredDevice
from nvr.onvif.discovery import discover_devices
from nvr.ui import strings as S


class DiscoveryWorker(QThread):
    finished_ok = Signal(list)
    failed = Signal(str)

    def run(self) -> None:  # noqa: N802
        try:
            devices = discover_devices(timeout=4.0, retries=3)
            self.finished_ok.emit(devices)
        except Exception as exc:
            self.failed.emit(str(exc))


class DiscoveryDialog(QDialog):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(S.DISCOVER)
        self.resize(720, 420)
        self.devices: list[DiscoveredDevice] = []
        layout = QVBoxLayout(self)
        self.status = QLabel("Нажмите «Поиск», чтобы найти камеры WS-Discovery.")
        layout.addWidget(self.status)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Имя", "Адрес", "Порт", "Модель"])
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        layout.addWidget(self.table)
        creds = QHBoxLayout()
        self.username = QLineEdit()
        self.username.setPlaceholderText("Логин")
        self.password = QLineEdit()
        self.password.setPlaceholderText("Пароль")
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        creds.addWidget(self.username)
        creds.addWidget(self.password)
        layout.addLayout(creds)
        row = QHBoxLayout()
        self.btn_search = QPushButton(S.SEARCH)
        self.btn_search.clicked.connect(self.start_search)
        row.addWidget(self.btn_search)
        row.addStretch(1)
        layout.addLayout(row)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Добавить выбранную")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(S.CANCEL)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.worker: DiscoveryWorker | None = None

    def start_search(self) -> None:
        self.btn_search.setEnabled(False)
        self.status.setText("Идёт поиск камер…")
        self.worker = DiscoveryWorker(self)
        self.worker.finished_ok.connect(self._on_found)
        self.worker.failed.connect(self._on_fail)
        self.worker.start()

    def _on_found(self, devices: list) -> None:
        self.btn_search.setEnabled(True)
        self.devices = devices
        self.table.setRowCount(0)
        for device in devices:
            row = self.table.rowCount()
            self.table.insertRow(row)
            self.table.setItem(row, 0, QTableWidgetItem(device.name or device.host))
            self.table.setItem(row, 1, QTableWidgetItem(device.host))
            self.table.setItem(row, 2, QTableWidgetItem(str(device.port)))
            self.table.setItem(row, 3, QTableWidgetItem(device.hardware))
        if devices:
            self.status.setText(f"Найдено устройств: {len(devices)}")
            self.table.selectRow(0)
        else:
            self.status.setText(S.DISCOVERY_EMPTY)

    def _on_fail(self, message: str) -> None:
        self.btn_search.setEnabled(True)
        self.status.setText(f"Ошибка поиска: {message}")

    def closeEvent(self, event) -> None:  # noqa: N802
        worker = self.worker
        if worker is not None and worker.isRunning():
            worker.requestInterruption()
            worker.wait(300)
        super().closeEvent(event)

    def selected_camera(self) -> Camera | None:
        row = self.table.currentRow()
        if row < 0 or row >= len(self.devices):
            return None
        device = self.devices[row]
        path = "/onvif/device_service"
        if device.xaddrs:
            from nvr.onvif.parse import parse_xaddr_host_port

            _host, _port, path = parse_xaddr_host_port(device.xaddrs[0])
        return Camera(
            name=device.name or device.host,
            host=device.host,
            port=device.port or 80,
            username=self.username.text().strip(),
            password=self.password.text(),
            onvif_path=path,
            model=device.hardware,
        )
