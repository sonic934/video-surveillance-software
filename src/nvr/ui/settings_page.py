"""Страница настроек записи и хранения."""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from nvr import __version__
from nvr.models import AppSettings
from nvr.ui import strings as S
from nvr.update import GITHUB_OWNER, GITHUB_REPO


class SettingsPage(QWidget):
    checkUpdatesRequested = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("Параметры записи и хранения"))
        form = QFormLayout()
        self.mode = QComboBox()
        self.mode.addItem(S.RECORD_OFF, "off")
        self.mode.addItem(S.RECORD_CONTINUOUS, "continuous")
        self.mode.addItem(S.RECORD_MOTION, "motion")
        self.mode.addItem(S.RECORD_BOTH, "both")
        self.segment = QSpinBox()
        self.segment.setRange(1, 60)
        self.segment.setSuffix(" мин")
        self.storage = QLineEdit()
        browse = QPushButton("Обзор…")
        browse.clicked.connect(self._browse_storage)
        storage_row = QHBoxLayout()
        storage_row.addWidget(self.storage)
        storage_row.addWidget(browse)
        self.retention = QSpinBox()
        self.retention.setRange(1, 365)
        self.retention.setSuffix(" дн.")
        self.min_free = QDoubleSpinBox()
        self.min_free.setRange(0.5, 1000)
        self.min_free.setSuffix(" ГБ")
        self.container = QComboBox()
        self.container.addItem("MKV (рекомендуется)", "mkv")
        self.container.addItem("MP4", "mp4")
        self.threshold = QDoubleSpinBox()
        self.threshold.setRange(1, 80)
        self.post = QSpinBox()
        self.post.setRange(3, 180)
        self.post.setSuffix(" с")
        self.snapshots = QLineEdit()
        snap_browse = QPushButton("Обзор…")
        snap_browse.clicked.connect(self._browse_snap)
        snap_row = QHBoxLayout()
        snap_row.addWidget(self.snapshots)
        snap_row.addWidget(snap_browse)
        self.auto_connect = QCheckBox("Подключать камеры при запуске")
        self.check_updates = QCheckBox("Проверять обновления при запуске")
        self.version_label = QLabel(f"Версия {__version__}")
        self.repo_label = QLabel(f"Обновления: github.com/{GITHUB_OWNER}/{GITHUB_REPO}")
        self.btn_check_updates = QPushButton("Проверить обновления")
        self.btn_check_updates.clicked.connect(self.checkUpdatesRequested.emit)
        form.addRow("Режим записи", self.mode)
        form.addRow("Длина сегмента", self.segment)
        form.addRow("Папка архива", storage_row)
        form.addRow("Хранить записи", self.retention)
        form.addRow("Минимум свободно", self.min_free)
        form.addRow("Контейнер", self.container)
        form.addRow("Порог движения", self.threshold)
        form.addRow("Дозапись после движения", self.post)
        form.addRow("Папка снимков", snap_row)
        form.addRow("", self.auto_connect)
        form.addRow("", self.check_updates)
        layout.addLayout(form)
        self.btn_save = QPushButton(S.SAVE)
        layout.addWidget(self.btn_save)
        layout.addWidget(QLabel("О программе"))
        layout.addWidget(self.version_label)
        layout.addWidget(self.repo_label)
        layout.addWidget(self.btn_check_updates)
        layout.addStretch(1)

    def load(self, settings: AppSettings) -> None:
        rec = settings.recording
        self.mode.setCurrentIndex(max(0, self.mode.findData(rec.mode)))
        self.segment.setValue(int(rec.segment_minutes))
        self.storage.setText(rec.storage_path)
        self.retention.setValue(int(rec.retention_days))
        self.min_free.setValue(float(rec.min_free_gb))
        self.container.setCurrentIndex(max(0, self.container.findData(rec.container)))
        self.threshold.setValue(float(rec.motion_threshold))
        self.post.setValue(int(rec.motion_post_seconds))
        self.snapshots.setText(settings.snapshot_path)
        self.auto_connect.setChecked(settings.auto_connect)
        self.check_updates.setChecked(settings.check_updates)

    def apply_to(self, settings: AppSettings) -> AppSettings:
        settings.recording.mode = str(self.mode.currentData())
        settings.recording.segment_minutes = int(self.segment.value())
        settings.recording.storage_path = self.storage.text().strip()
        settings.recording.retention_days = int(self.retention.value())
        settings.recording.min_free_gb = float(self.min_free.value())
        settings.recording.container = str(self.container.currentData())
        settings.recording.motion_threshold = float(self.threshold.value())
        settings.recording.motion_post_seconds = int(self.post.value())
        settings.snapshot_path = self.snapshots.text().strip()
        settings.auto_connect = self.auto_connect.isChecked()
        settings.check_updates = self.check_updates.isChecked()
        return settings

    def _browse_storage(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Папка архива", self.storage.text())
        if path:
            self.storage.setText(path)

    def _browse_snap(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Папка снимков", self.snapshots.text())
        if path:
            self.snapshots.setText(path)
