"""Страница настроек записи и хранения."""

from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QImage, QPixmap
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
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from nvr import __version__
from nvr.access import ROLE_ADMIN, ROLE_LABELS, ROLE_OPERATOR, ROLE_VIEWER
from nvr.models import AppSettings
from nvr.recorder.storage import EMERGENCY_FREE_GB, archive_usage_bytes, format_archive_usage
from nvr.ui import strings as S
from nvr.update import GITHUB_OWNER, GITHUB_REPO
from nvr.users import delete_user, load_users, upsert_user


def _qr_pixmap(payload: str) -> QPixmap:
    try:
        import qrcode
    except ImportError:
        return QPixmap()
    qr = qrcode.QRCode(border=2, box_size=4)
    qr.add_data(payload)
    qr.make(fit=True)
    matrix = qr.get_matrix()
    size = len(matrix)
    image = QImage(size, size, QImage.Format.Format_RGB32)
    for y, row in enumerate(matrix):
        for x, dark in enumerate(row):
            image.setPixel(x, y, 0xFF111111 if dark else 0xFFFFFFFF)
    return QPixmap.fromImage(image).scaled(140, 140, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.FastTransformation)


log = logging.getLogger(__name__)


def _hint(text: str) -> QLabel:
    label = QLabel(text)
    label.setWordWrap(True)
    label.setStyleSheet("color: #9aa3b2;")
    return label


class SettingsPage(QWidget):
    checkUpdatesRequested = Signal()
    testDetectionRequested = Signal()
    usageReady = Signal(str)
    notifyTestDone = Signal(str, bool, str)
    modelStatus = Signal(str)
    modelDownloadDone = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._notify_camera_ids: list[str] = []
        self._notify_cameras: list = []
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
        self.stall = QSpinBox()
        self.stall.setRange(8, 180)
        self.stall.setSuffix(" с")
        self.stall_alert = QSpinBox()
        self.stall_alert.setRange(10, 600)
        self.stall_alert.setSuffix(" с")
        self.prevent_sleep = QCheckBox("Не давать Windows уснуть, пока идёт запись")
        self.btn_gap_report = QPushButton("Отчёт о пропусках записи")
        self.btn_gap_report.clicked.connect(self._show_gap_report)
        record_form.addRow("Режим записи", self.mode)
        record_form.addRow("Длина сегмента", self.segment)
        record_form.addRow("Контейнер", self.container)
        record_form.addRow("Считать запись зависшей через", self.stall)
        record_form.addRow("Сообщить в Telegram через", self.stall_alert)
        record_form.addRow(self.prevent_sleep)
        record_form.addRow(self.btn_gap_report)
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
        self.pre = QSpinBox()
        self.pre.setRange(0, 60)
        self.pre.setSuffix(" с")
        motion_form.addRow("Дозапись после движения", self.post)
        motion_form.addRow("Предзапись до движения", self.pre)
        motion_form.addRow(_hint("Порог сравнивает соседние кадры. Дозапись продолжает файл после окончания движения."))
        self.loud_sound = QCheckBox("Громкий звук начинает запись и пишет журнал")
        self.loud_sound_db = QDoubleSpinBox()
        self.loud_sound_db.setRange(-60, 0)
        self.loud_sound_db.setSuffix(" дБ")
        motion_form.addRow(self.loud_sound)
        motion_form.addRow("Порог громкого звука", self.loud_sound_db)
        layout.addWidget(motion_box)

        self.smart_detect = QCheckBox("Искать людей и транспорт, а не любое движение")
        self.detect_person = QCheckBox("Люди")
        self.detect_vehicle = QCheckBox("Транспорт")
        self.detect_confidence = QDoubleSpinBox()
        self.detect_confidence.setRange(0.10, 0.95)
        self.detect_confidence.setSingleStep(0.05)
        self.detect_confidence.setDecimals(2)
        smart_box = QGroupBox("Умная детекция")
        smart_form = QFormLayout(smart_box)
        smart_form.addRow(self.smart_detect)
        smart_form.addRow(self.detect_person)
        smart_form.addRow(self.detect_vehicle)
        smart_form.addRow("Порог уверенности", self.detect_confidence)
        self.detect_model = QComboBox()
        self.detect_model.addItem("YOLOv8n — быстрее", "yolov8n")
        self.detect_model.addItem("YOLOv8s — точнее", "yolov8s")
        self.detect_backend = QComboBox()
        self.detect_backend.addItem("Процессор", "cpu")
        self.detect_backend.addItem("Авто", "auto")
        self.detect_backend.addItem("OpenCL", "opencl")
        self.detect_min_size = QDoubleSpinBox()
        self.detect_min_size.setRange(0.0, 0.2)
        self.detect_min_size.setSingleStep(0.001)
        self.detect_min_size.setDecimals(3)
        self.detect_roi = QCheckBox("Увеличивать область движения для мелких объектов")
        self.detect_overlay = QCheckBox("Показывать рамки и номера треков")
        self.btn_benchmark = QPushButton("Проверить скорость и выбрать модель")
        self.btn_benchmark.clicked.connect(self._benchmark_detect)
        self.btn_download_model = QPushButton("Скачать YOLOv8s, если её нет")
        self.btn_download_model.clicked.connect(self._download_accurate_model)
        smart_form.addRow("Модель", self.detect_model)
        smart_form.addRow("Ускорение", self.detect_backend)
        smart_form.addRow("Минимальный размер", self.detect_min_size)
        smart_form.addRow(self.detect_roi)
        smart_form.addRow(self.detect_overlay)
        smart_form.addRow(self.btn_benchmark)
        smart_form.addRow(self.btn_download_model)
        self.detect_status = QLabel("Модель: ещё не проверялась")
        self.detect_status.setWordWrap(True)
        self.btn_test_detect = QPushButton("Проверить детекцию на текущем кадре")
        self.btn_test_detect.clicked.connect(self.testDetectionRequested.emit)
        smart_form.addRow("Состояние модели", self.detect_status)
        smart_form.addRow(self.btn_test_detect)
        smart_form.addRow(
            _hint(
                "Сначала срабатывает движение, затем лёгкая модель YOLOv8n проверяет кадр на процессоре. "
                "Ночью порог человека остаётся низким, а транспорт ниже 0.45 не считается тревогой. "
                "Неподвижный объект не повторяет тревогу. В архиве и журнале кнопка «Это ложная тревога» запоминает область. "
                "Для канала двухлинзовой камеры классы и зона задаются в карточке камеры. "
                "Если модель не найдена, запись по движению работает как раньше."
            )
        )
        layout.addWidget(smart_box)

        notify_box = QGroupBox("Тревожные уведомления")
        notify_form = QFormLayout(notify_box)
        self.tg_enabled = QCheckBox("Telegram")
        self.tg_token = QLineEdit()
        self.tg_token.setEchoMode(QLineEdit.EchoMode.Password)
        self.tg_chat = QLineEdit()
        self.tg_proxy = QLineEdit()
        self.tg_proxy.setPlaceholderText("socks5://127.0.0.1:1080 или http://127.0.0.1:8080")
        self.vk_enabled = QCheckBox("VK")
        self.vk_token = QLineEdit()
        self.vk_token.setEchoMode(QLineEdit.EchoMode.Password)
        self.vk_peer = QLineEdit()
        self.notify_person = QCheckBox("Люди")
        self.notify_vehicle = QCheckBox("Транспорт")
        self.notify_motion = QCheckBox("Любое движение")
        self.notify_recording = QCheckBox("Остановка и восстановление записи")
        self.notify_visit = QCheckBox("Проход через линию или зону")
        self.notify_daily = QCheckBox("Вечерняя сводка журнала")
        self.daily_summary = QCheckBox("Считать сводку журнала за день")
        self.notify_cooldown = QSpinBox()
        self.notify_cooldown.setRange(5, 3600)
        self.notify_cooldown.setSuffix(" с")
        self.btn_tg_test = QPushButton("Проверить Telegram")
        self.btn_vk_test = QPushButton("Проверить VK")
        self.btn_tg_test.clicked.connect(self._test_telegram)
        self.btn_vk_test.clicked.connect(self._test_vk)
        notify_form.addRow(self.tg_enabled)
        notify_form.addRow("Токен бота", self.tg_token)
        notify_form.addRow("Chat id", self.tg_chat)
        notify_form.addRow("Прокси Telegram", self.tg_proxy)
        notify_form.addRow(self.btn_tg_test)
        self.notify_status = QLabel("Каналы уведомлений: ещё не проверялись")
        self.notify_status.setWordWrap(True)
        notify_form.addRow("Состояние каналов", self.notify_status)
        notify_form.addRow(self.vk_enabled)
        notify_form.addRow("Токен сообщества", self.vk_token)
        notify_form.addRow("Peer id", self.vk_peer)
        notify_form.addRow(self.btn_vk_test)
        notify_form.addRow(self.notify_person)
        notify_form.addRow(self.notify_vehicle)
        notify_form.addRow(self.notify_motion)
        notify_form.addRow(self.notify_recording)
        notify_form.addRow(self.notify_visit)
        notify_form.addRow(self.notify_daily)
        notify_form.addRow(self.daily_summary)
        self.notify_cameras = QListWidget()
        self.notify_cameras.setMaximumHeight(120)
        notify_form.addRow("Камеры", self.notify_cameras)
        notify_form.addRow("Пауза между тревогами", self.notify_cooldown)
        notify_form.addRow(
            _hint(
                "Токены шифруются так же, как пароли камер. "
                "Для Telegram создайте бота у @BotFather и напишите ему любое сообщение, затем укажите chat id. "
                "Для VK нужен ключ сообщества с правом сообщений и peer id получателя. "
                "Если Telegram недоступен, тревога остаётся в очереди на диске и уходит, когда связь вернётся, с пометкой «задержано». "
                "Если VK настроен, пока Telegram молчит, та же тревога уходит в VK. "
                "Прокси нужен, если Telegram открывается только через VPN или локальный SOCKS5/HTTP. "
                "Если отмечены все камеры или список пуст, тревоги приходят со всех камер."
            )
        )
        layout.addWidget(notify_box)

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

        remote_box = QGroupBox("Телефон")
        remote_form = QFormLayout(remote_box)
        self.remote_enabled = QCheckBox("Сервер для телефона в локальной сети")
        self.remote_port = QSpinBox()
        self.remote_port.setRange(1024, 65535)
        self.remote_pair = QLabel("")
        self.remote_pair.setWordWrap(True)
        self.remote_qr = QLabel("")
        self.remote_qr.setMinimumHeight(140)
        remote_form.addRow(self.remote_enabled)
        remote_form.addRow("Порт", self.remote_port)
        remote_form.addRow("Сопряжение", self.remote_pair)
        remote_form.addRow(self.remote_qr)
        remote_form.addRow(
            _hint(
                "Сервер слушает локальную сеть по HTTP. Сначала создайте пользователя: без него телефон не войдёт. "
                "Для доступа извне используйте VPN. Не открывайте порт в интернет без VPN. "
                "Облачного посредника нет. Вход — код сопряжения и пользователь программы."
            )
        )
        layout.addWidget(remote_box)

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

        users_box = QGroupBox("Пользователи и доступ")
        users_layout = QVBoxLayout(users_box)
        self.users_list = QListWidget()
        self.users_list.setMinimumHeight(90)
        users_layout.addWidget(self.users_list)
        user_form = QFormLayout()
        self.user_name = QLineEdit()
        self.user_password = QLineEdit()
        self.user_password.setEchoMode(QLineEdit.EchoMode.Password)
        self.user_password.setPlaceholderText("не короче 8 символов")
        self.user_role = QComboBox()
        self.user_role.addItem(ROLE_LABELS[ROLE_ADMIN], ROLE_ADMIN)
        self.user_role.addItem(ROLE_LABELS[ROLE_OPERATOR], ROLE_OPERATOR)
        self.user_role.addItem(ROLE_LABELS[ROLE_VIEWER], ROLE_VIEWER)
        user_form.addRow("Имя", self.user_name)
        user_form.addRow("Пароль", self.user_password)
        user_form.addRow("Роль", self.user_role)
        users_layout.addLayout(user_form)
        user_buttons = QHBoxLayout()
        self.btn_user_save = QPushButton("Сохранить пользователя")
        self.btn_user_delete = QPushButton("Удалить пользователя")
        self.btn_user_save.clicked.connect(self._save_user)
        self.btn_user_delete.clicked.connect(self._delete_user)
        user_buttons.addWidget(self.btn_user_save)
        user_buttons.addWidget(self.btn_user_delete)
        users_layout.addLayout(user_buttons)
        users_layout.addWidget(
            _hint(
                "Пока список пуст, программа открывается без пароля. "
                "Первый пользователь с ролью «Администратор» включает вход при запуске и при открытии из области уведомлений. "
                "Администратор меняет настройки, камеры и пользователей. "
                "Оператор смотрит камеры, управляет PTZ, записью и экспортом архива. "
                "Наблюдатель только смотрит живое видео и архив. "
                "Пароли хранятся как хеш PBKDF2, исходный пароль в файл не записывается."
            )
        )
        layout.addWidget(users_box)
        self.users_box = users_box
        self.reload_users()

        self.btn_save = QPushButton(S.SAVE)
        layout.addWidget(self.btn_save)
        layout.addStretch(1)
        scroll.setWidget(body)
        outer.addWidget(scroll)
        self.usageReady.connect(self.usage_label_set)
        self.notifyTestDone.connect(self._notify_test_done)
        self.modelStatus.connect(self.detect_status_set)
        self.modelDownloadDone.connect(lambda: self.btn_download_model.setEnabled(True))

    def load(self, settings: AppSettings) -> None:
        rec = settings.recording
        self.mode.setCurrentIndex(max(0, self.mode.findData(rec.mode)))
        self.segment.setValue(int(rec.segment_minutes))
        self.storage.setText(rec.storage_path)
        self.quota.setValue(float(rec.max_archive_gb or 50))
        self.retention.setValue(max(0, int(rec.retention_days)))
        self.refresh_usage(rec.storage_path, rec.max_archive_gb)
        self.container.setCurrentIndex(max(0, self.container.findData(rec.container)))
        self.stall.setValue(int(rec.stall_seconds or 20))
        self.stall_alert.setValue(int(rec.stall_alert_seconds or 30))
        self.prevent_sleep.setChecked(bool(rec.prevent_sleep))
        self.threshold.setValue(float(rec.motion_threshold))
        self.post.setValue(int(rec.motion_post_seconds))
        self.pre.setValue(int(getattr(rec, "motion_pre_seconds", 8) or 0))
        self.loud_sound.setChecked(bool(getattr(rec, "loud_sound", False)))
        self.loud_sound_db.setValue(float(getattr(rec, "loud_sound_db", -18.0) or -18.0))
        self.smart_detect.setChecked(rec.smart_detect)
        self.detect_person.setChecked(rec.detect_person)
        self.detect_vehicle.setChecked(rec.detect_vehicle)
        self.detect_confidence.setValue(float(rec.detect_confidence))
        self.detect_model.setCurrentIndex(max(0, self.detect_model.findData(getattr(rec, "detect_model", "yolov8n"))))
        self.detect_backend.setCurrentIndex(max(0, self.detect_backend.findData(getattr(rec, "detect_backend", "cpu"))))
        self.detect_min_size.setValue(float(getattr(rec, "detect_min_size", 0.0015) or 0.0015))
        self.detect_roi.setChecked(bool(getattr(rec, "detect_roi", True)))
        self.detect_overlay.setChecked(bool(getattr(rec, "detect_overlay", False)))
        notify = settings.notify or {}
        self.tg_enabled.setChecked(bool(notify.get("telegram_enabled")))
        self.tg_token.setText(str(notify.get("telegram_token") or ""))
        self.tg_chat.setText(str(notify.get("telegram_chat_id") or ""))
        self.tg_proxy.setText(str(notify.get("telegram_proxy") or ""))
        self.vk_enabled.setChecked(bool(notify.get("vk_enabled")))
        self.vk_token.setText(str(notify.get("vk_token") or ""))
        self.vk_peer.setText(str(notify.get("vk_peer_id") or ""))
        self.notify_person.setChecked(bool(notify.get("notify_person", True)))
        self.notify_vehicle.setChecked(bool(notify.get("notify_vehicle", True)))
        self.notify_motion.setChecked(bool(notify.get("notify_motion", False)))
        self.notify_recording.setChecked(bool(notify.get("notify_recording", True)))
        self.notify_visit.setChecked(bool(notify.get("notify_visit", False)))
        self.notify_daily.setChecked(bool(notify.get("notify_daily_summary", False)))
        self.daily_summary.setChecked(bool(settings.recording.daily_summary))
        self.notify_cooldown.setValue(int(notify.get("cooldown_seconds") or 60))
        self._notify_camera_ids = [str(item) for item in (notify.get("camera_ids") or [])]
        self._reload_notify_cameras()
        self.snapshots.setText(settings.snapshot_path)
        self.auto_connect.setChecked(settings.auto_connect)
        self.autostart.setChecked(settings.autostart)
        self.close_to_tray.setChecked(settings.close_to_tray)
        self.check_updates.setChecked(settings.check_updates)
        self.show_timestamp.setChecked(settings.show_tile_timestamp)
        self.raise_priority.setChecked(settings.raise_process_priority)
        self.remote_enabled.setChecked(settings.remote_enabled)
        self.remote_port.setValue(int(settings.remote_port or 8765))
        self.show_pairing(settings.remote_token, settings.remote_port)

    def set_detect_status(self, text: str) -> None:
        self.detect_status.setText(text)

    def _benchmark_detect(self) -> None:
        from nvr.detect.objects import benchmark_detector, recommend_model

        chosen = recommend_model()
        fast = benchmark_detector("yolov8n", str(self.detect_backend.currentData() or "cpu"), repeats=2)
        accurate = benchmark_detector("yolov8s", str(self.detect_backend.currentData() or "cpu"), repeats=2)
        self.detect_model.setCurrentIndex(max(0, self.detect_model.findData(chosen)))
        self.detect_status.setText(
            f"YOLOv8n: {fast.get('ms', 0):.0f} мс, {fast.get('backend')}. "
            f"YOLOv8s: {accurate.get('ms', 0):.0f} мс, {accurate.get('backend')}. "
            f"Рекомендуется {chosen}."
        )

    def apply_to(self, settings: AppSettings) -> AppSettings:
        settings.recording.mode = str(self.mode.currentData())
        settings.recording.segment_minutes = int(self.segment.value())
        settings.recording.storage_path = self.storage.text().strip()
        settings.recording.max_archive_gb = float(self.quota.value())
        settings.recording.retention_days = int(self.retention.value())
        settings.recording.container = str(self.container.currentData())
        settings.recording.stall_seconds = int(self.stall.value())
        settings.recording.stall_alert_seconds = int(self.stall_alert.value())
        settings.recording.prevent_sleep = self.prevent_sleep.isChecked()
        settings.recording.motion_threshold = float(self.threshold.value())
        settings.recording.motion_post_seconds = int(self.post.value())
        settings.recording.motion_pre_seconds = int(self.pre.value())
        settings.recording.loud_sound = self.loud_sound.isChecked()
        settings.recording.loud_sound_db = float(self.loud_sound_db.value())
        settings.recording.daily_summary = self.daily_summary.isChecked()
        settings.recording.smart_detect = self.smart_detect.isChecked()
        settings.recording.detect_person = self.detect_person.isChecked()
        settings.recording.detect_vehicle = self.detect_vehicle.isChecked()
        settings.recording.detect_confidence = float(self.detect_confidence.value())
        settings.recording.detect_model = str(self.detect_model.currentData() or "yolov8n")
        settings.recording.detect_backend = str(self.detect_backend.currentData() or "cpu")
        settings.recording.detect_min_size = float(self.detect_min_size.value())
        settings.recording.detect_roi = self.detect_roi.isChecked()
        settings.recording.detect_overlay = self.detect_overlay.isChecked()
        settings.notify = {
            "telegram_enabled": self.tg_enabled.isChecked(),
            "telegram_token": self.tg_token.text().strip(),
            "telegram_chat_id": self.tg_chat.text().strip(),
            "telegram_proxy": self.tg_proxy.text().strip(),
            "vk_enabled": self.vk_enabled.isChecked(),
            "vk_token": self.vk_token.text().strip(),
            "vk_peer_id": self.vk_peer.text().strip(),
            "notify_person": self.notify_person.isChecked(),
            "notify_vehicle": self.notify_vehicle.isChecked(),
            "notify_motion": self.notify_motion.isChecked(),
            "notify_recording": self.notify_recording.isChecked(),
            "notify_visit": self.notify_visit.isChecked(),
            "notify_daily_summary": self.notify_daily.isChecked(),
            "cooldown_seconds": int(self.notify_cooldown.value()),
            "camera_ids": self._selected_notify_cameras(),
        }
        settings.snapshot_path = self.snapshots.text().strip()
        settings.auto_connect = self.auto_connect.isChecked()
        settings.autostart = self.autostart.isChecked()
        settings.close_to_tray = self.close_to_tray.isChecked()
        settings.check_updates = self.check_updates.isChecked()
        settings.show_tile_timestamp = self.show_timestamp.isChecked()
        settings.raise_process_priority = self.raise_priority.isChecked()
        settings.remote_enabled = self.remote_enabled.isChecked()
        settings.remote_port = int(self.remote_port.value())
        return settings

    def show_pairing(self, token: str, port: int) -> None:
        from nvr.remote import lan_ip, pairing_payload

        if not token:
            self.remote_pair.setText("Код появится после сохранения настроек.")
            self.remote_qr.clear()
            return
        payload = pairing_payload(lan_ip(), int(port), token)
        self.remote_pair.setText(payload)
        self.remote_qr.setPixmap(_qr_pixmap(payload))

    def set_cameras(self, cameras) -> None:
        self._notify_cameras = list(cameras or [])
        self._reload_notify_cameras()

    def _reload_notify_cameras(self) -> None:
        selected = set(self._notify_camera_ids)
        self.notify_cameras.clear()
        for camera in self._notify_cameras:
            item = QListWidgetItem(camera.name or camera.id)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setData(Qt.ItemDataRole.UserRole, camera.id)
            checked = not selected or camera.id in selected
            item.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
            self.notify_cameras.addItem(item)

    def _selected_notify_cameras(self) -> list[str]:
        if self.notify_cameras.count() == 0:
            return list(self._notify_camera_ids)
        checked: list[str] = []
        for index in range(self.notify_cameras.count()):
            item = self.notify_cameras.item(index)
            if item.checkState() == Qt.CheckState.Checked:
                checked.append(str(item.data(Qt.ItemDataRole.UserRole)))
        if len(checked) == self.notify_cameras.count():
            return []
        return checked

    def refresh_usage(self, storage_path: str, quota_gb: float) -> None:
        self.usage_label.setText("Архив: считаю объём…")
        quota = float(quota_gb)

        def _work() -> None:
            try:
                used = archive_usage_bytes(Path(storage_path)) if storage_path else 0
                self.usageReady.emit(format_archive_usage(used, quota))
            except Exception:
                log.exception("Не удалось посчитать объём архива")
                self.usageReady.emit("Архив: объём недоступен")

        import threading

        threading.Thread(target=_work, name="settings-usage", daemon=True).start()

    def usage_label_set(self, text: str) -> None:
        self.usage_label.setText(text)

    def detect_status_set(self, text: str) -> None:
        self.detect_status.setText(text)

    def set_notify_status(self, text: str) -> None:
        self.notify_status.setText(text)

    def _show_gap_report(self) -> None:
        from nvr.recorder.gaps import format_gap_report

        QMessageBox.information(self, "Пропуски записи", format_gap_report())

    def _browse_storage(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Папка архива", self.storage.text())
        if path:
            self.storage.setText(path)

    def _test_telegram(self) -> None:
        self._run_notify_test("Telegram", self._send_telegram_test)

    def _send_telegram_test(self) -> None:
        from nvr.notify import send_telegram

        send_telegram(
            self.tg_token.text().strip(),
            self.tg_chat.text().strip(),
            "Проверка уведомлений OnvifNvr",
            proxy=self.tg_proxy.text().strip(),
        )

    def _test_vk(self) -> None:
        self._run_notify_test("VK", self._send_vk_test)

    def _send_vk_test(self) -> None:
        from nvr.notify import send_vk

        send_vk(self.vk_token.text().strip(), self.vk_peer.text().strip(), "Проверка уведомлений OnvifNvr")

    def _run_notify_test(self, title: str, sender) -> None:
        import threading

        self.notify_status.setText(f"{title}: проверяю связь…")

        def _work() -> None:
            try:
                sender()
            except Exception as exc:
                self.notifyTestDone.emit(title, False, str(exc))
                return
            self.notifyTestDone.emit(title, True, "")

        threading.Thread(target=_work, name="notify-test", daemon=True).start()

    def _notify_test_done(self, title: str, ok: bool, message: str) -> None:
        if ok:
            self.notify_status.setText(f"{title}: доступен")
            QMessageBox.information(self, title, "Тестовое сообщение отправлено.")
            return
        self.notify_status.setText(f"{title}: нет связи")
        QMessageBox.warning(self, title, message)

    def _download_accurate_model(self) -> None:
        import threading

        from nvr.detect.objects import download_model, find_model_file

        if find_model_file("yolov8s") is not None:
            self.detect_status.setText("YOLOv8s уже есть на диске.")
            return
        self.detect_status.setText("Скачиваю YOLOv8s…")
        self.btn_download_model.setEnabled(False)

        def _progress(done: int, total: int) -> None:
            if total > 0:
                text = f"Скачиваю YOLOv8s: {done * 100 // total}%"
            else:
                text = f"Скачиваю YOLOv8s: {done // (1024 * 1024)} МБ"
            self.modelStatus.emit(text)

        def _work() -> None:
            try:
                path = download_model("yolov8s", progress=_progress)
            except Exception as exc:
                self.modelStatus.emit(f"YOLOv8s не скачалась: {exc}")
                self.modelDownloadDone.emit()
                return
            self.modelStatus.emit(f"YOLOv8s сохранена: {path}")
            self.modelDownloadDone.emit()

        threading.Thread(target=_work, name="model-download", daemon=True).start()

    def _browse_snap(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Папка снимков", self.snapshots.text())
        if path:
            self.snapshots.setText(path)

    def reload_users(self) -> None:
        self.users_list.clear()
        for user in load_users():
            self.users_list.addItem(f"{user.username} — {ROLE_LABELS.get(user.role, user.role)}")

    def set_users_enabled(self, enabled: bool) -> None:
        self.users_box.setEnabled(enabled)

    def _save_user(self) -> None:
        try:
            upsert_user(self.user_name.text(), self.user_password.text(), str(self.user_role.currentData()))
        except ValueError as exc:
            QMessageBox.warning(self, "Пользователи", str(exc))
            return
        self.user_password.clear()
        self.reload_users()
        sync = getattr(self.window(), "_sync_remote", None)
        if callable(sync):
            sync()
        QMessageBox.information(self, "Пользователи", "Пользователь сохранён. Пароль записан только в виде хеша.")

    def _delete_user(self) -> None:
        item = self.users_list.currentItem()
        name = self.user_name.text().strip()
        if item is not None and not name:
            name = item.text().split(" — ", 1)[0]
        if not name:
            QMessageBox.warning(self, "Пользователи", "Выберите пользователя или укажите имя.")
            return
        try:
            delete_user(name)
        except ValueError as exc:
            QMessageBox.warning(self, "Пользователи", str(exc))
            return
        self.reload_users()
