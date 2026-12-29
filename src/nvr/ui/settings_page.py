"""Страница настроек записи и хранения."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from nvr import __version__
from nvr.models import AppSettings
from nvr.recorder.storage import EMERGENCY_FREE_GB, archive_usage_bytes, format_archive_usage
from nvr.ui import strings as S
from nvr.update import GITHUB_OWNER, GITHUB_REPO


def _hint(text: str) -> QLabel:
    label = QLabel(text)
    label.setWordWrap(True)
    label.setStyleSheet("color: #9aa3b2;")
    return label


class SettingsPage(QWidget):
    checkUpdatesRequested = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        outer = QVBoxLayout(self)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        body = QWidget()
        layout = QVBoxLayout(body)

        self.mode = QComboBox()
        self.mode.addItem(S.RECORD_OFF, "off")
        self.mode.addItem(S.RECORD_CONTINUOUS, "continuous")
        self.mode.addItem(S.RECORD_MOTION, "motion")
        self.mode.addItem(S.RECORD_BOTH, "both")
        self.segment = QSpinBox()
        self.segment.setRange(1, 60)
        self.segment.setSuffix(" мин")
        self.container = QComboBox()
        self.container.addItem("MKV (рекомендуется)", "mkv")
        self.container.addItem("MP4", "mp4")
        record_box = QGroupBox("Запись")
        record_form = QFormLayout(record_box)
        record_form.addRow("Режим записи", self.mode)
        record_form.addRow("Длина сегмента", self.segment)
        record_form.addRow("Контейнер", self.container)
        record_form.addRow(
            _hint(
                "Кнопка «Запись» на экране просмотра включает постоянную запись и ставит здесь режим «Постоянная». "
                "«Остановить запись» выключает запись и ставит режим «Выкл». "
                "У двухлинзовой камеры запись каждого канала задаётся в карточке камеры. "
                "Отдельные каналы обрезаются и перекодируются, поэтому процессор нагружен сильнее, "
                "чем при записи всего кадра без перекодирования. Дополнительный поток снижает нагрузку и размер архива."
            )
        )
        layout.addWidget(record_box)

        self.storage = QLineEdit()
        browse = QPushButton("Обзор…")
        browse.clicked.connect(self._browse_storage)
        storage_row = QHBoxLayout()
        storage_row.addWidget(self.storage)
        storage_row.addWidget(browse)
        self.quota = QDoubleSpinBox()
        self.quota.setRange(1, 100000)
        self.quota.setDecimals(1)
        self.quota.setSuffix(" ГБ")
        self.usage_label = QLabel("Архив: —")
        self.retention = QSpinBox()
        self.retention.setRange(0, 365)
        self.retention.setSuffix(" дн.")
        self.retention.setSpecialValueText("без ограничения")
        storage_box = QGroupBox("Хранение")
        storage_form = QFormLayout(storage_box)
        storage_form.addRow("Папка архива", storage_row)
        storage_form.addRow("Максимальный объём архива", self.quota)
        storage_form.addRow("Занято архивом", self.usage_label)
        storage_form.addRow("Срок хранения", self.retention)
        storage_form.addRow(
            _hint(
                "Когда папка записей превышает квоту, удаляются самые старые сегменты всех камер. "
                "Срок хранения — дополнительное ограничение, его можно выключить. "
                f"Если на диске остаётся меньше {EMERGENCY_FREE_GB:.0f} ГБ, запись останавливается "
                "и старые файлы удаляются, чтобы диск не заполнился полностью."
            )
        )
        layout.addWidget(storage_box)

        self.threshold = QDoubleSpinBox()
        self.threshold.setRange(1, 80)
        self.post = QSpinBox()
        self.post.setRange(3, 180)
        self.post.setSuffix(" с")
        motion_box = QGroupBox("Детекция движения")
        motion_form = QFormLayout(motion_box)
        motion_form.addRow("Порог движения", self.threshold)
        motion_form.addRow("Дозапись после движения", self.post)
        motion_form.addRow(_hint("Порог сравнивает соседние кадры. Дозапись продолжает файл после окончания движения."))
        layout.addWidget(motion_box)

        self.snapshots = QLineEdit()
        snap_browse = QPushButton("Обзор…")
        snap_browse.clicked.connect(self._browse_snap)
        snap_row = QHBoxLayout()
        snap_row.addWidget(self.snapshots)
        snap_row.addWidget(snap_browse)
        snap_box = QGroupBox("Снимки")
        snap_form = QFormLayout(snap_box)
        snap_form.addRow("Папка снимков", snap_row)
        snap_form.addRow(_hint("Снимок сохраняет выбранный канал, в том числе половину двухлинзовой камеры."))
        layout.addWidget(snap_box)

        self.auto_connect = QCheckBox("Подключать камеры при запуске")
        self.autostart = QCheckBox("Запускать вместе с Windows")
        self.autostart.setToolTip(
            "Программа стартует при входе в Windows для текущего пользователя, без прав администратора. "
            "При таком запуске окно сразу сворачивается в область уведомлений, запись продолжается."
        )
        self.close_to_tray = QCheckBox("При закрытии окна сворачивать в область уведомлений")
        self.close_to_tray.setToolTip(
            "Крестик прячет окно, запись и камеры продолжают работать. "
            "Полный выход — пункт «Выход» в меню значка у часов."
        )
        self.raise_priority = QCheckBox("Повышенный приоритет процесса")
        self.raise_priority.setToolTip(
            "По умолчанию выключено. Если включить, Windows ставит приоритет AboveNormal, "
            "не выше. Потоки декодирования остаются с обычным приоритетом."
        )
        self.show_timestamp = QCheckBox("Показывать время поверх видео")
        self.show_timestamp.setToolTip(
            "Многие камеры сами рисуют дату и время на кадре. "
            "Оставьте выключенным, чтобы наша метка не перекрывала метку камеры."
        )
        view_box = QGroupBox("Просмотр")
        view_layout = QVBoxLayout(view_box)
        view_layout.addWidget(self.auto_connect)
        view_layout.addWidget(self.autostart)
        view_layout.addWidget(self.close_to_tray)
        view_layout.addWidget(self.raise_priority)
        view_layout.addWidget(self.show_timestamp)
        view_layout.addWidget(
            _hint(
                "Метка времени программы выключена, если камера уже рисует свою. "
                "Автозапуск пишет команду в реестр текущего пользователя. "
                "Значок у часов: открыть окно, включить или выключить запись, выйти."
            )
        )
        layout.addWidget(view_box)

        self.check_updates = QCheckBox("Проверять обновления при запуске")
        self.version_label = QLabel(f"Версия {__version__}")
        self.repo_label = QLabel(f"Обновления: github.com/{GITHUB_OWNER}/{GITHUB_REPO}")
        self.btn_check_updates = QPushButton("Проверить обновления")
        self.btn_check_updates.clicked.connect(self.checkUpdatesRequested.emit)
        update_box = QGroupBox("Обновления")
        update_layout = QVBoxLayout(update_box)
        update_layout.addWidget(self.check_updates)
        update_layout.addWidget(self.version_label)
        update_layout.addWidget(self.repo_label)
        update_layout.addWidget(self.btn_check_updates)
        layout.addWidget(update_box)

        self.btn_save = QPushButton(S.SAVE)
        layout.addWidget(self.btn_save)
        layout.addStretch(1)
        scroll.setWidget(body)
        outer.addWidget(scroll)

    def load(self, settings: AppSettings) -> None:
        rec = settings.recording
        self.mode.setCurrentIndex(max(0, self.mode.findData(rec.mode)))
        self.segment.setValue(int(rec.segment_minutes))
        self.storage.setText(rec.storage_path)
        self.quota.setValue(float(rec.max_archive_gb or 50))
        self.retention.setValue(max(0, int(rec.retention_days)))
        self.refresh_usage(rec.storage_path, rec.max_archive_gb)
        self.container.setCurrentIndex(max(0, self.container.findData(rec.container)))
        self.threshold.setValue(float(rec.motion_threshold))
        self.post.setValue(int(rec.motion_post_seconds))
        self.snapshots.setText(settings.snapshot_path)
        self.auto_connect.setChecked(settings.auto_connect)
        self.autostart.setChecked(settings.autostart)
        self.close_to_tray.setChecked(settings.close_to_tray)
        self.check_updates.setChecked(settings.check_updates)
        self.show_timestamp.setChecked(settings.show_tile_timestamp)
        self.raise_priority.setChecked(settings.raise_process_priority)

    def apply_to(self, settings: AppSettings) -> AppSettings:
        settings.recording.mode = str(self.mode.currentData())
        settings.recording.segment_minutes = int(self.segment.value())
        settings.recording.storage_path = self.storage.text().strip()
        settings.recording.max_archive_gb = float(self.quota.value())
        settings.recording.retention_days = int(self.retention.value())
        settings.recording.container = str(self.container.currentData())
        settings.recording.motion_threshold = float(self.threshold.value())
        settings.recording.motion_post_seconds = int(self.post.value())
        settings.snapshot_path = self.snapshots.text().strip()
        settings.auto_connect = self.auto_connect.isChecked()
        settings.autostart = self.autostart.isChecked()
        settings.close_to_tray = self.close_to_tray.isChecked()
        settings.check_updates = self.check_updates.isChecked()
        settings.show_tile_timestamp = self.show_timestamp.isChecked()
        settings.raise_process_priority = self.raise_priority.isChecked()
        return settings

    def refresh_usage(self, storage_path: str, quota_gb: float) -> None:
        used = archive_usage_bytes(Path(storage_path)) if storage_path else 0
        self.usage_label.setText(format_archive_usage(used, float(quota_gb)))

    def _browse_storage(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Папка архива", self.storage.text())
        if path:
            self.storage.setText(path)

    def _browse_snap(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Папка снимков", self.snapshots.text())
        if path:
            self.snapshots.setText(path)
