"""Главное окно: вкладки, дерево камер, сетка, PTZ, архив и настройки."""

from __future__ import annotations

import logging
import os
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from nvr.access import (
    PERM_ARCHIVE_EXPORT,
    PERM_CAMERAS,
    PERM_PTZ,
    PERM_RECORD,
    PERM_SETTINGS,
    PERM_SNAPSHOT,
    ROLE_LABELS,
    role_allows,
)
from nvr.autostart import set_enabled as set_autostart
from nvr.config import save_settings
from nvr.mediaio import write_image
from nvr.models import (
    RECORD_CHANNELS,
    RECORD_WHOLE,
    SPLIT_NONE,
    STREAM_AUTO,
    STREAM_MAIN,
    STREAM_SUB,
    AppSettings,
    Camera,
    channel_record_mode,
)
from nvr.onvif.client import OnvifClient, OnvifError
from nvr.recorder.recorder import RecorderService
from nvr.streams.crop import crop_frame
from nvr.streams.manager import StreamManager, channel_quality, needed_qualities
from nvr.streams.presenter import LivePresenter, TileTarget
from nvr.paths import default_snapshot_dir
from nvr.recorder.storage import archive_usage_bytes, format_archive_usage
from nvr.shutdown import arm_exit_watchdog
from nvr.single_instance import release_single_instance
from nvr.sysinfo import apply_process_priority, cpu_percent, process_ram_mb
from nvr.ui.camera_dialog import CameraDialog
from nvr.ui.camera_tree import CameraTree
from nvr.ui.devices_page import DevicesPage
from nvr.ui.discovery_dialog import DiscoveryDialog
from nvr.ui.live_grid import LiveGrid
from nvr.ui.playback_widget import PlaybackWidget
from nvr.ui.ptz_panel import PtzPanel
from nvr.notify import NotifySettings
from nvr.remote import RemoteHub, RemoteServer, new_pair_token
from nvr.ui.login_dialog import LoginDialog
from nvr.ui.journal_widget import JournalWidget
from nvr.ui.settings_page import SettingsPage
from nvr.ui.tray import TrayController, app_icon
from nvr.users import User, auth_enabled
from nvr.ui.update_dialog import CheckWorker, offer_update
from nvr.ui.icons import set_button_icon, svg_icon
from nvr.ui import strings as S

log = logging.getLogger(__name__)

STREAM_TOOLTIP = (
    "Авто: дополнительный поток в сетке и основной, когда канал увеличен. "
    "У двухлинзовой камеры обе половины берутся из одного потока, поэтому поток "
    "декодируется один раз. Если для половин выбраны разные потоки, открываются оба, "
    "и каждый поток всё равно декодируется только один раз."
)
RECORD_CPU_HINT = (
    "Запись отдельных каналов обрезает кадр и перекодирует видео, поэтому процессор "
    "нагружен сильнее, чем при записи всего кадра без перекодирования. "
    "Дополнительный поток снижает нагрузку и размер архива."
)


class FrameBridge(QObject):
    frameReady = Signal(str, object)
    statusReady = Signal(str, str)
    usageReady = Signal(object, float)
    usageFailed = Signal()


class PtzLoadWorker(QThread):
    loaded = Signal(str, object, object)
    failed = Signal(str, str)

    def __init__(self, camera: Camera, parent=None) -> None:
        super().__init__(parent)
        self.camera = camera

    def run(self) -> None:  # noqa: N802
        try:
            client = OnvifClient(
                self.camera.host,
                self.camera.port,
                self.camera.username,
                self.camera.password,
                self.camera.onvif_path,
                timeout=(2.0, 3.0),
            )
            client.connect()
            presets = client.get_presets()
        except Exception as exc:
            self.failed.emit(self.camera.id, str(exc))
            return
        self.loaded.emit(self.camera.id, client, presets)


class ProbeWorker(QThread):
    finished_ok = Signal(object)
    failed = Signal(str)

    def __init__(self, camera: Camera, parent=None) -> None:
        super().__init__(parent)
        self.camera = camera

    def run(self) -> None:  # noqa: N802
        try:
            client = OnvifClient(
                self.camera.host,
                self.camera.port,
                self.camera.username,
                self.camera.password,
                self.camera.onvif_path,
                timeout=(2.0, 4.0),
            )
            client.connect()
            client.apply_to_camera(self.camera)
        except Exception as exc:
            self.failed.emit(str(exc))
            return
        self.finished_ok.emit(self.camera)


class PtzCommandWorker(QThread):
    failed = Signal(str)
    presetsReady = Signal(object)

    def __init__(self, client: OnvifClient, action: str, payload: tuple = (), parent=None) -> None:
        super().__init__(parent)
        self.client = client
        self.action = action
        self.payload = payload

    def run(self) -> None:  # noqa: N802
        try:
            if self.action == "move":
                pan, tilt, zoom = self.payload
                self.client.continuous_move(pan, tilt, zoom)
            elif self.action == "stop":
                self.client.stop()
            elif self.action == "goto":
                self.client.goto_preset(str(self.payload[0]))
            elif self.action == "set":
                self.client.set_preset(str(self.payload[0]))
            elif self.action == "presets":
                self.presetsReady.emit(self.client.get_presets())
        except Exception as exc:
            self.failed.emit(str(exc))


class MainWindow(QMainWindow):
    def __init__(self, settings: AppSettings, demo: bool = False) -> None:
        super().__init__()
        self.settings = settings
        self.demo = demo
        self.setWindowTitle(S.APP_TITLE)
        icon = app_icon()
        if not icon.isNull():
            self.setWindowIcon(icon)
        self.resize(1280, 760)
        self._force_quit = False
        self._tray: TrayController | None = None
        self.start_in_tray = False
        self.current_user: User | None = None
        self.locked = False
        self.streams = StreamManager()
        self.recorder = RecorderService(settings.recording)
        self.remote = RemoteServer(WindowHub(self))
        self.presenter = LivePresenter(self.streams, self.recorder)
        self.bridge = FrameBridge()
        self.bridge.statusReady.connect(self._on_status_ui)
        self.bridge.usageReady.connect(self._apply_archive_usage)
        self.bridge.usageFailed.connect(self._archive_usage_failed)
        self.selected_channel_key = settings.selected_channel_key
        self.selected_camera_id = settings.selected_camera_id
        self.motion_flags: dict[str, float] = {}
        self._ptz_client: OnvifClient | None = None
        self._ptz_camera_id = ""
        self._update_worker: CheckWorker | None = None
        self._update_manual = False
        self._probe_worker: ProbeWorker | None = None
        self._ptz_worker: PtzLoadWorker | None = None
        self._probe_then_add = False
        self._runtime_started = False
        self._usage_checked_at = 0.0
        self._last_recording_error = ""

        root = QWidget()
        self.setCentralWidget(root)
        outer = QVBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(self._build_topbar())
        self.stack = QStackedWidget()
        outer.addWidget(self.stack, 1)
        outer.addWidget(self._build_footer())
        self.stack.addWidget(self._build_live_page())
        self.playback = PlaybackWidget()
        self.stack.addWidget(self.playback)
        self.devices = DevicesPage()
        self.stack.addWidget(self.devices)
        self.settings_page = SettingsPage()
        self.stack.addWidget(self.settings_page)
        self.journal = JournalWidget()
        self.stack.addWidget(self.journal)
        self.journal.openMoment.connect(self.open_visit_moment)

        self.devices.addRequested.connect(self.add_camera)
        self.devices.discoverRequested.connect(self.discover_cameras)
        self.devices.editRequested.connect(self.edit_camera)
        self.devices.deleteRequested.connect(self.delete_camera)
        self.devices.connectRequested.connect(self.connect_camera)
        self.settings_page.btn_save.clicked.connect(self.save_settings_page)
        self.settings_page.checkUpdatesRequested.connect(lambda: self.check_for_updates(manual=True))
        self.settings_page.testDetectionRequested.connect(self.test_detection)
        self.settings_page.load(settings)
        self.settings_page.set_cameras(settings.cameras)

        self.stats_timer = QTimer(self)
        self.stats_timer.timeout.connect(self._update_stats)
        self.stats_timer.start(1000)
        self.frame_timer = QTimer(self)
        self.frame_timer.timeout.connect(self._poll_frames)
        self.frame_timer.start(40)
        self.notify_timer = QTimer(self)
        self.notify_timer.timeout.connect(self._refresh_notify_status)
        self.notify_timer.start(3000)
        cpu_percent()
        self._refresh_all()
        try:
            from nvr.bootlog import fault_handle
            from nvr.gui_watchdog import start_gui_watchdog

            start_gui_watchdog(fault_handle())
        except Exception:
            log.exception("Не удалось запустить сторож GUI")
        self._setup_tray()
        self.apply_access()

    def start_runtime(self) -> None:
        """Фоновые службы после показа окна: запись, потоки, статистика диска."""
        if self._runtime_started:
            return
        self._runtime_started = True
        self.recorder.start()
        self.recorder.notify_settings = NotifySettings.from_dict(self.settings.notify)
        self.recorder.notifier.bind_settings(self.recorder.notify_settings)
        self._sync_remote()
        self.presenter.start()
        apply_process_priority(self.settings.raise_process_priority)
        if self.settings.auto_connect or self.demo:
            self._start_streams()
        self._update_ptz_panel()
        self._update_stats()
        if self.start_in_tray and self._tray_ready():
            self.hide_to_tray()

    def schedule_journal_backfill(self) -> None:
        import threading

        def _work() -> None:
            try:
                from nvr.journal import backfill_from_events

                imported = backfill_from_events()
                if imported:
                    log.info("В журнал перенесено событий детекции: %s", imported)
            except Exception:
                log.exception("Не удалось перенести события детекции в журнал")

        threading.Thread(target=_work, name="journal-backfill", daemon=True).start()

    def schedule_startup_update_check(self) -> None:
        if self.demo or not self.settings.check_updates:
            return
        QTimer.singleShot(1500, lambda: self.check_for_updates(manual=False))

    def test_detection(self) -> None:
        from nvr.detect.objects import draw_detections
        from nvr.ui.video_widget import ndarray_to_qimage

        camera, channel = self.channel_by_key(self.selected_channel_key)
        if camera is None or channel is None:
            QMessageBox.information(self, "Детекция", "Сначала выберите канал на вкладке «Просмотр».")
            return
        stream = self.streams.get(camera.id)
        frame = None
        if stream is not None:
            frame = stream.latest_frame("main")
            if frame is None:
                frame = stream.latest_frame()
        if frame is None:
            QMessageBox.information(self, "Детекция", "Нет текущего кадра. Дождитесь живого видео.")
            return
        detector = self.recorder.objects
        if not detector.available:
            self.settings_page.set_detect_status(detector.status_text())
            QMessageBox.warning(self, "Детекция", detector.status_text())
            return
        try:
            found = detector.detect(
                frame,
                channel.crop,
                confidence=float(self.settings.recording.detect_confidence),
                classes={"person", "vehicle"},
            )
            from nvr.detect.suppress import filter_suppressed

            found = filter_suppressed(channel.key, found)
        except Exception as exc:
            log.exception("Проверка детекции не удалась")
            self.settings_page.set_detect_status(detector.status_text())
            QMessageBox.warning(self, "Детекция", f"Проверка не удалась: {exc}")
            return
        from nvr.streams.crop import crop_frame

        drawn = draw_detections(crop_frame(frame, channel.crop), found)
        self.settings_page.set_detect_status(detector.status_text())
        dialog = QMessageBox(self)
        dialog.setWindowTitle("Проверка детекции")
        if found:
            labels = ", ".join(
                f"{'человек' if item.kind == 'person' else 'транспорт'} {item.confidence:.2f}" for item in found
            )
            dialog.setText(f"{channel.name}: {labels}")
        else:
            dialog.setText(f"{channel.name}: людей и транспорта на этом кадре не видно.")
        image = ndarray_to_qimage(drawn)
        if not image.isNull():
            dialog.setIconPixmap(QPixmap.fromImage(image).scaled(640, 360, Qt.AspectRatioMode.KeepAspectRatio))
        dialog.exec()

    def open_visit_moment(self, camera_id: str, channel_index: int, moment) -> None:
        self._show_tab(1)
        if len(self.tab_buttons) > 1:
            self.tab_buttons[1].setChecked(True)
        self.playback.open_moment(camera_id, channel_index, moment)

    def check_for_updates(self, manual: bool = False) -> None:
        if self._update_worker and self._update_worker.isRunning():
            return
        self._update_manual = manual
        worker = CheckWorker(self)
        worker.found.connect(self._on_update_found)
        worker.current.connect(self._on_update_current)
        worker.failed.connect(self._on_update_failed)
        self._update_worker = worker
        worker.start()

    def _on_update_found(self, release) -> None:
        offer_update(self, release)

    def _on_update_current(self) -> None:
        if self._update_manual:
            QMessageBox.information(self, "Обновления", "Установлена последняя версия.")

    def _on_update_failed(self, message: str) -> None:
        log.info("Проверка обновлений не удалась: %s", message)
        if self._update_manual:
            QMessageBox.warning(self, "Обновления", f"Не удалось проверить обновления: {message}")

    def _build_topbar(self) -> QWidget:
        bar = QWidget()
        bar.setObjectName("TopBar")
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(10, 6, 10, 6)
        brand = QLabel("Видеонаблюдение ONVIF")
        brand.setObjectName("Brand")
        layout.addWidget(brand)
        self.tab_group = QButtonGroup(self)
        self.tab_group.setExclusive(True)
        tabs = [
            ("Просмотр", 0, "grid", "#d7faff"),
            ("Архив", 1, "film", "#d7faff"),
            ("Камеры", 2, "camera", "#3ddc84"),
            ("Настройки", 3, "gear", "#d7faff"),
            ("Журнал", 4, "search", "#d7faff"),
        ]
        self.tab_buttons: list[QPushButton] = []
        for text, index, icon_name, color in tabs:
            btn = QPushButton(text)
            btn.setObjectName("TabButton")
            btn.setCheckable(True)
            btn.setIcon(svg_icon(icon_name, color, 18))
            btn.clicked.connect(lambda _=False, i=index: self._show_tab(i))
            self.tab_group.addButton(btn, index)
            layout.addWidget(btn)
            self.tab_buttons.append(btn)
        self.tab_buttons[0].setChecked(True)
        layout.addStretch(1)
        self.chip_online = QLabel("● 0 онлайн")
        self.chip_online.setObjectName("ChipOnline")
        self.chip_rec = QLabel("● REC")
        self.chip_rec.setObjectName("ChipRec")
        self.chip_rec.hide()
        self.clock_label = QLabel(datetime.now().strftime("%H:%M:%S"))
        self.clock_label.setObjectName("ClockLabel")
        layout.addWidget(self.chip_online)
        layout.addWidget(self.chip_rec)
        layout.addWidget(self.clock_label)
        return bar

    def _build_footer(self) -> QWidget:
        footer = QWidget()
        footer.setObjectName("StatusFooter")
        layout = QHBoxLayout(footer)
        layout.setContentsMargins(10, 4, 10, 4)
        self.lbl_cpu = QLabel("ЦП: —")
        self.lbl_ram = QLabel("ОЗУ: —")
        self.lbl_disk = QLabel("Архив: —")
        self.lbl_cpu.setMinimumWidth(78)
        self.lbl_ram.setMinimumWidth(92)
        self.lbl_disk.setMinimumWidth(150)
        for lbl in (self.lbl_cpu, self.lbl_ram, self.lbl_disk):
            lbl.setObjectName("StatLabel")
            layout.addWidget(lbl)
        self.archive_bar = QProgressBar()
        self.archive_bar.setRange(0, 100)
        self.archive_bar.setValue(0)
        self.archive_bar.setFixedWidth(180)
        self.archive_bar.setTextVisible(False)
        layout.addWidget(self.archive_bar)
        layout.addStretch(1)
        return footer

    def _build_live_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)

        side = QWidget()
        side.setObjectName("SidePanel")
        side.setFixedWidth(220)
        side_layout = QVBoxLayout(side)
        side_layout.setContentsMargins(8, 8, 8, 8)
        title = QLabel("Камеры")
        title.setObjectName("PanelTitle")
        side_layout.addWidget(title)
        self.tree = CameraTree()
        self.tree.channelSelected.connect(self._select_channel)
        self.tree.channelActivated.connect(self._open_enlarged)
        self.tree.contextMenuRequested.connect(self._tree_context_menu)
        side_layout.addWidget(self.tree, 1)
        self.btn_discover = QPushButton("Найти ONVIF-камеры")
        self.btn_discover.setObjectName("GhostButton")
        self.btn_add = QPushButton("+ Добавить")
        self.btn_add.setObjectName("GhostButton")
        self.btn_discover.clicked.connect(self.discover_cameras)
        self.btn_add.clicked.connect(self.add_camera)
        side_layout.addWidget(self.btn_discover)
        side_layout.addWidget(self.btn_add)
        body.addWidget(side)

        self.grid = LiveGrid()
        self.grid.channelSelected.connect(self._select_channel)
        self.grid.channelActivated.connect(self._toggle_enlarge)
        self.grid.contextMenuRequested.connect(self._tile_context_menu)
        self.grid.speakerClicked.connect(self._toggle_live_sound)
        self._live_audio = None
        self._audible_key = ""
        body.addWidget(self.grid, 1)

        self.ptz = PtzPanel()
        self.ptz.moveRequested.connect(self._ptz_move)
        self.ptz.stopRequested.connect(self._ptz_stop)
        self.ptz.gotoPreset.connect(self._ptz_goto)
        self.ptz.setPreset.connect(self._ptz_set)
        self.ptz.refreshPresets.connect(self._ptz_refresh)
        body.addWidget(self.ptz)
        layout.addLayout(body, 1)

        bottom = QWidget()
        bottom.setObjectName("BottomBar")
        bottom_layout = QHBoxLayout(bottom)
        bottom_layout.setContentsMargins(10, 6, 10, 6)
        self.layout_group = QButtonGroup(self)
        self.layout_group.setExclusive(True)
        self.layout_buttons: dict[int, QPushButton] = {}
        for size in (1, 4, 9, 16):
            btn = QPushButton(str(size))
            btn.setObjectName("LayoutButton")
            btn.setCheckable(True)
            btn.clicked.connect(lambda _=False, s=size: self._set_layout(s))
            self.layout_group.addButton(btn)
            bottom_layout.addWidget(btn)
            self.layout_buttons[size] = btn
        self.layout_buttons.get(self.settings.layout, self.layout_buttons[4]).setChecked(True)
        bottom_layout.addSpacing(24)
        self.btn_snapshot = QPushButton("Снимок")
        self.btn_snapshot.setObjectName("ActionButton")
        set_button_icon(self.btn_snapshot, "camera-shot", "#d7faff")
        self.btn_record = QPushButton("Запись")
        self._record_mode_before_stop = "continuous"
        self.btn_record.setObjectName("ActionButton")
        self.btn_record.setCheckable(True)
        set_button_icon(self.btn_record, "record", "#ff5a67")
        self.btn_snapshot.clicked.connect(self.take_snapshot)
        self.btn_record.clicked.connect(self.toggle_record)
        bottom_layout.addWidget(self.btn_snapshot)
        bottom_layout.addWidget(self.btn_record)
        bottom_layout.addStretch(1)
        layout.addWidget(bottom)
        return page

    def _show_tab(self, index: int) -> None:
        previous = self.stack.currentIndex()
        if 0 <= index < len(self.tab_buttons):
            self.tab_buttons[index].setChecked(True)
        self.stack.setCurrentIndex(index)
        if previous == 1 and index != 1:
            self.playback.pause_hidden()
        if index == 1:
            self.playback.cameras = self.settings.cameras
            self.playback.storage = Path(self.settings.recording.storage_path)
            self.playback._fill_tree()
        QTimer.singleShot(0, lambda index=index: self._after_tab(index))

    def _after_tab(self, index: int) -> None:
        if self.stack.currentIndex() != index:
            return
        if index == 1:
            storage = self.settings.recording.storage_path
            if getattr(self.playback, "storage", None) == Path(storage) and self.playback.players:
                self.playback.resume_visible()
            else:
                self.playback.set_context_async(self.settings.cameras, storage)
            online = {camera.id for camera in self.settings.cameras if (stream := self.streams.get(camera.id)) and stream.status == "live"}
            self.playback.set_online(online)
            recording_keys: set[str] = set()
            for camera in self.settings.cameras:
                for channel in camera.channels():
                    recording = self.recorder.channel_is_recording(camera.id, channel.index)
                    if self.demo and channel_record_mode(camera, channel.index, self.settings.recording.mode) == "continuous":
                        recording = True
                    if recording:
                        recording_keys.add(channel.key)
            self.playback.set_recording(recording_keys)
        if index == 2:
            self.devices.set_cameras(self.settings.cameras)
        if index == 3:
            self.settings_page.load(self.settings)
            self.settings_page.set_cameras(self.settings.cameras)
            self.settings_page.set_detect_status(self.recorder.objects.status_text())
            self.settings_page.set_notify_status(self.recorder.notifier.status_text())
            self._refresh_archive_usage(force=True)
        if index == 4:
            self.journal.set_cameras(self.settings.cameras)
            self.journal.reload()

    def camera_by_id(self, camera_id: str) -> Camera | None:
        for camera in self.settings.cameras:
            if camera.id == camera_id:
                return camera
        return None

    def channel_by_key(self, key: str):
        for camera in self.settings.cameras:
            for channel in camera.channels():
                if channel.key == key:
                    return camera, channel
        return None, None

    def _refresh_all(self) -> None:
        enlarged = self.grid.enlarged_key
        self.grid.set_layout_size(self.settings.layout)
        self.grid.set_channels(self.settings.cameras)
        if enlarged and any(channel.key == enlarged for camera in self.settings.cameras for channel in camera.channels()):
            self.grid.enlarged_key = enlarged
            self.grid._rebuild()
        self._apply_tile_flags()
        if not self.selected_channel_key:
            channels = []
            for camera in self.settings.cameras:
                channels.extend(camera.channels())
            if channels:
                self.selected_channel_key = channels[0].key
                self.selected_camera_id = channels[0].camera_id
        self.tree.set_cameras(self.settings.cameras, self.selected_channel_key)
        self.devices.set_cameras(self.settings.cameras)
        self.settings_page.set_cameras(self.settings.cameras)
        self.grid.selected_key = self.selected_channel_key
        if self._runtime_started:
            self._update_ptz_panel()
        self._sync_record_button()

    def _visible_channel_keys(self) -> set[str]:
        return {channel.key for channel in self.grid.visible_channels()}

    def _qualities_for_cameras(self) -> dict[str, set[str]]:
        visible = self._visible_channel_keys()
        enlarged = self.grid.enlarged_key
        qualities: dict[str, set[str]] = {}
        for camera in self.settings.cameras:
            if camera.enabled:
                qualities[camera.id] = needed_qualities(camera, enlarged, visible)
        return qualities

    def _start_streams(self) -> None:
        quality = self._qualities_for_cameras()
        for camera in self.settings.cameras:
            if not camera.enabled:
                continue
            stream = self.streams.ensure(camera, quality.get(camera.id, {"sub"}))
            if not stream._bound:
                stream.add_status_listener(self._on_status_thread)
                stream._bound = True
        self.streams.sync(self.settings.cameras, quality)
        for camera in self.settings.cameras:
            stream = self.streams.get(camera.id)
            if stream and not stream._bound:
                stream.add_status_listener(self._on_status_thread)
                stream._bound = True
        self.recorder.sync(self.settings.cameras, self.settings.recording)

    def _apply_tile_flags(self) -> None:
        for tile in self.grid.tiles.values():
            tile.show_timestamp = self.settings.show_tile_timestamp
            tile.update()

    def _on_status_thread(self, camera_id: str, status: str) -> None:
        self.bridge.statusReady.emit(camera_id, status)

    def _toggle_live_sound(self, key: str) -> None:
        from nvr.audio import StreamAudio

        if self._audible_key == key:
            self._stop_live_sound()
            return
        self._stop_live_sound()
        camera, _channel = self.channel_by_key(key)
        if camera is None:
            return
        url = camera.sub_rtsp or camera.main_rtsp
        if not url:
            return
        audio = StreamAudio(url)
        audio.start()
        self._live_audio = audio
        self._audible_key = key
        tile = self.grid.tile(key)
        if tile is not None:
            tile.set_audible(True)

    def _stop_live_sound(self) -> None:
        audio = self._live_audio
        self._live_audio = None
        key = self._audible_key
        self._audible_key = ""
        if audio is not None:
            audio.stop()
        tile = self.grid.tile(key) if key else None
        if tile is not None:
            tile.set_audible(False)

    def _poll_frames(self) -> None:
        live = self.stack.currentIndex() == 0
        self._publish_tile_targets(live)
        now = datetime.now().timestamp()
        for key in self.presenter.take_motion():
            self.motion_flags[key] = now + 2.0
        if not live:
            self._stop_live_sound()
            return
        self._update_live_sound()
        for camera in self.settings.cameras:
            self._render_camera_frame(camera)

    def _update_live_sound(self) -> None:
        audio = self._live_audio
        if audio is None or not self._audible_key:
            return
        tile = self.grid.tile(self._audible_key)
        if tile is not None:
            tile.set_audible(True, audio.level_db)
        if audio.error and tile is not None:
            tile.set_audible(False)
            tile.status = audio.error
        if not getattr(self.settings.recording, "loud_sound", False):
            return
        threshold = float(getattr(self.settings.recording, "loud_sound_db", -18.0) or -18.0)
        if audio.level_db < threshold:
            return
        camera, channel = self.channel_by_key(self._audible_key)
        if camera is None or channel is None:
            return
        self.recorder.note_loud_sound(camera.id, channel)

    def _publish_tile_targets(self, live: bool) -> None:
        if not live:
            self.presenter.set_targets([])
            return
        targets: list[TileTarget] = []
        enlarged = self.grid.enlarged_key
        for camera in self.settings.cameras:
            if not camera.enabled:
                continue
            for channel in camera.channels():
                tile = self.grid.tile(channel.key)
                if tile is None:
                    continue
                targets.append(
                    TileTarget(
                        key=channel.key,
                        camera_id=camera.id,
                        crop=channel.crop,
                        quality=channel_quality(channel.stream or STREAM_AUTO, enlarged == channel.key),
                        width=max(1, tile.width()),
                        height=max(1, tile.height()),
                        enlarged=enlarged == channel.key,
                    )
                )
        self.presenter.set_targets(targets)

    def _render_camera_frame(self, camera: Camera) -> None:
        now = datetime.now().timestamp()
        for channel in camera.channels():
            tile = self.grid.tile(channel.key)
            if tile is None:
                continue
            image = self.presenter.take_image(channel.key)
            recording = self.recorder.channel_is_recording(camera.id, channel.index)
            health = self.recorder.channel_health(camera.id, channel.index)
            if self.demo and channel_record_mode(camera, channel.index, self.settings.recording.mode) == "continuous":
                recording = True
                health = "ok"
            motion = self.motion_flags.get(channel.key, 0) > now
            flags_changed = (
                tile.title != channel.name
                or tile.recording != recording
                or tile.record_health != health
                or tile.motion != motion
                or tile.status != ""
                or tile.show_timestamp != self.settings.show_tile_timestamp
            )
            tile.title = channel.name
            tile.host = camera.host
            tile.recording = recording
            tile.record_health = health
            tile.motion = motion
            tile.status = ""
            tile.show_timestamp = self.settings.show_tile_timestamp
            tile.overlays = list(self.recorder.overlays.get(channel.key, [])) if self.settings.recording.detect_overlay else []
            if image is not None:
                tile.set_ready_image(image)
            elif tile.overlays:
                tile.update()
            elif flags_changed:
                tile.update()

    def _on_status_ui(self, camera_id: str, status: str) -> None:
        self.tree.set_status(camera_id, status)
        camera = self.camera_by_id(camera_id)
        if not camera:
            return
        labels = {
            "connecting": S.STATUS_CONNECTING,
            "live": S.STATUS_LIVE,
            "offline": S.STATUS_OFFLINE,
            "reconnecting": S.STATUS_RECONNECTING,
            "stopped": S.STATUS_STOPPED,
            "no-url": S.STATUS_NO_URL,
        }
        text = labels.get(status, status)
        if status != "live":
            for channel in camera.channels():
                tile = self.grid.tile(channel.key)
                if tile:
                    tile.status = text
                    tile.update()
        self.tree.set_cameras(self.settings.cameras, self.selected_channel_key)

    def _select_channel(self, key: str) -> None:
        if not key:
            return
        self.selected_channel_key = key
        camera, _channel = self.channel_by_key(key)
        if camera:
            self.selected_camera_id = camera.id
        self.grid.selected_key = key
        for tile_key, tile in self.grid.tiles.items():
            tile.selected = tile_key == key
            tile.update()
        self.settings.selected_channel_key = key
        self.settings.selected_camera_id = self.selected_camera_id
        self._update_ptz_panel()

    def _toggle_enlarge(self, key: str) -> None:
        if not key:
            return
        self.grid.enlarge(key)
        self._select_channel(key)
        self._start_streams()

    def _open_enlarged(self, key: str) -> None:
        if not key:
            return
        if self.grid.enlarged_key != key:
            self.grid.enlarge(key)
        self._select_channel(key)
        self._start_streams()

    def _set_layout(self, size: int) -> None:
        self.settings.layout = size
        self.grid.enlarged_key = ""
        self.grid.set_layout_size(size)
        self._persist()
        self._start_streams()

    def _update_ptz_panel(self) -> None:
        camera = self.camera_by_id(self.selected_camera_id)
        enabled = bool(camera and camera.ptz_supported and self.can(PERM_PTZ))
        self.ptz.set_enabled_ptz(enabled)
        if enabled and camera and camera.host and camera.host != "demo":
            if self._ptz_client is not None and self._ptz_camera_id == camera.id:
                return
            if self._ptz_worker is not None and self._ptz_worker.isRunning() and self._ptz_camera_id == camera.id:
                return
            self._ptz_client = None
            self._ptz_camera_id = camera.id
            self.ptz.set_presets([])
            worker = PtzLoadWorker(camera, self)
            worker.loaded.connect(self._on_ptz_loaded)
            worker.failed.connect(self._on_ptz_failed)
            self._ptz_worker = worker
            worker.start()
        elif enabled and camera and camera.host == "demo":
            from nvr.models import PtzPreset

            self.ptz.set_presets([PtzPreset("1", "Двор"), PtzPreset("2", "Калитка")])
            self._ptz_client = None
            self._ptz_camera_id = camera.id if camera else ""
        else:
            self._ptz_client = None
            self._ptz_camera_id = ""
            self.ptz.set_presets([])

    def _on_ptz_loaded(self, camera_id: str, client, presets) -> None:
        if camera_id != self.selected_camera_id:
            return
        self._ptz_client = client
        self._ptz_camera_id = camera_id
        self.ptz.set_presets(presets)

    def _on_ptz_failed(self, camera_id: str, message: str) -> None:
        if camera_id != self.selected_camera_id:
            return
        log.debug("PTZ недоступен для %s: %s", camera_id, message)
        self._ptz_client = None
        self.ptz.set_presets([])

    def _run_ptz(self, action: str, payload: tuple = ()) -> None:
        if not self.can(PERM_PTZ):
            return
        if self.demo or not self._ptz_client:
            return
        worker = PtzCommandWorker(self._ptz_client, action, payload, self)
        if action in ("goto", "set"):
            worker.failed.connect(lambda message: QMessageBox.warning(self, S.PTZ, message))
        elif action == "move":
            worker.failed.connect(lambda message: self.statusBar().showMessage(message, 4000))
        worker.start()

    def _ptz_move(self, pan: float, tilt: float, zoom: float) -> None:
        self._run_ptz("move", (pan, tilt, zoom))

    def _ptz_stop(self) -> None:
        self._run_ptz("stop")

    def _ptz_goto(self, token: str) -> None:
        self._run_ptz("goto", (token,))

    def _ptz_set(self, name: str) -> None:
        if self.demo or not self._ptz_client:
            return
        worker = PtzCommandWorker(self._ptz_client, "set", (name,), self)
        worker.failed.connect(lambda message: QMessageBox.warning(self, S.PTZ, message))
        worker.finished.connect(self._ptz_refresh)
        worker.start()

    def _ptz_refresh(self) -> None:
        if self.demo or not self._ptz_client:
            return
        worker = PtzCommandWorker(self._ptz_client, "presets", parent=self)
        worker.presetsReady.connect(lambda presets: self.ptz.set_presets(list(presets or [])))
        worker.start()

    def add_camera(self) -> None:
        if not self._require(PERM_CAMERAS):
            return
        dialog = CameraDialog(parent=self)
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        camera = dialog.result_camera()
        if camera.host:
            self._probe_camera(camera, add_after=True)
            return
        self._finish_add_camera(camera)

    def _live_camera_frame(self, camera_id: str):
        stream = self.streams.get(camera_id)
        if stream is None:
            return None
        frame = stream.latest_frame("main")
        if frame is None:
            frame = stream.latest_frame("sub")
        if frame is None:
            frame = stream.latest_frame()
        return None if frame is None else frame.copy()

    def edit_camera(self, camera_id: str) -> None:
        if not self._require(PERM_CAMERAS):
            return
        camera = self.camera_by_id(camera_id)
        if not camera:
            return
        dialog = CameraDialog(camera, parent=self)
        dialog.frame_provider = lambda camera_id=camera.id: self._live_camera_frame(camera_id)
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        dialog.result_camera()
        self._persist()
        self._refresh_all()
        self._start_streams()

    def delete_camera(self, camera_id: str) -> None:
        if not self._require(PERM_CAMERAS):
            return
        if QMessageBox.question(self, S.DELETE, S.CONFIRM_DELETE) != QMessageBox.StandardButton.Yes:
            return
        self.settings.cameras = [c for c in self.settings.cameras if c.id != camera_id]
        self.streams.stop(camera_id)
        self._persist()
        self._refresh_all()
        self._start_streams()

    def discover_cameras(self) -> None:
        if not self._require(PERM_CAMERAS):
            return
        dialog = DiscoveryDialog(self)
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        camera = dialog.selected_camera()
        if not camera:
            return
        self._probe_camera(camera, add_after=True)

    def connect_camera(self, camera_id: str) -> None:
        if not self._require(PERM_CAMERAS):
            return
        camera = self.camera_by_id(camera_id)
        if not camera:
            return
        self._probe_camera(camera, add_after=False)

    def _probe_camera(self, camera: Camera, add_after: bool = False) -> None:
        if not camera.host or camera.host == "demo":
            if add_after:
                self._finish_add_camera(camera)
            return
        if self._probe_worker and self._probe_worker.isRunning():
            self.statusBar().showMessage("Подключение к камере уже выполняется", 4000)
            return
        self._probe_then_add = add_after
        self.statusBar().showMessage(f"Подключение к {camera.name or camera.host}…")
        worker = ProbeWorker(camera, self)
        worker.finished_ok.connect(self._on_probe_ok)
        worker.failed.connect(self._on_probe_failed)
        self._probe_worker = worker
        worker.start()

    def _on_probe_ok(self, camera: Camera) -> None:
        self.statusBar().showMessage(
            f"{camera.name}: {camera.manufacturer} {camera.model}",
            5000,
        )
        if self._probe_then_add:
            self._finish_add_camera(camera)
            return
        self._persist()
        self._refresh_all()
        self._start_streams()

    def _on_probe_failed(self, message: str) -> None:
        QMessageBox.warning(self, S.CONNECT, f"{S.CONNECT_FAIL}: {message}")
        if self._probe_then_add and self._probe_worker is not None:
            # Камеру всё равно можно добавить: потоки откроются после ручной правки.
            self._finish_add_camera(self._probe_worker.camera)

    def _finish_add_camera(self, camera: Camera) -> None:
        if all(existing.id != camera.id for existing in self.settings.cameras):
            self.settings.cameras.append(camera)
        self._persist()
        self._refresh_all()
        self._start_streams()

    def take_snapshot(self) -> None:
        if not self._require(PERM_SNAPSHOT):
            return
        try:
            self._save_snapshot()
        except Exception as exc:
            log.exception("Снимок не сделан")
            self.statusBar().showMessage(f"{S.SNAPSHOT_FAIL}: {exc}", 6000)

    def _save_snapshot(self) -> None:
        camera, channel = self.channel_by_key(self.selected_channel_key)
        if camera is None or channel is None:
            return
        stream = self.streams.get(camera.id)
        frame = None
        if stream is not None:
            quality = channel_quality(channel.stream or STREAM_AUTO, self.grid.enlarged_key == channel.key)
            frame = stream.latest_frame(quality)
            if frame is None:
                frame = stream.latest_frame()
        if frame is None:
            reason = "Нет кадра выбранного канала"
            log.warning("Снимок не сделан: %s", reason)
            self.statusBar().showMessage(f"{S.SNAPSHOT_FAIL}. {reason}.", 6000)
            return
        cropped = crop_frame(frame, channel.crop)
        if cropped is None or getattr(cropped, "size", 0) == 0:
            reason = "Не удалось вырезать кадр канала"
            log.warning("Снимок не сделан: %s", reason)
            self.statusBar().showMessage(f"{S.SNAPSHOT_FAIL}. {reason}.", 6000)
            return
        folder = Path(self.settings.snapshot_path or default_snapshot_dir())
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        safe = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in channel.name) or "camera"
        path = folder / f"{safe}_{stamp}.jpg"
        folder.mkdir(parents=True, exist_ok=True)
        write_image(path, cropped)
        self.statusBar().showMessage(f"{S.SNAPSHOT_SAVED}: {path}", 6000)

    def toggle_record(self) -> None:
        if not self._require(PERM_RECORD):
            return
        if self._recording_requested():
            if self.settings.recording.mode != "off":
                self._record_mode_before_stop = self.settings.recording.mode
            self.settings.recording.mode = "off"
            self.recorder.force_stop = True
        else:
            restore = self._record_mode_before_stop if self._record_mode_before_stop != "off" else "continuous"
            self.settings.recording.mode = restore
            self.recorder.force_stop = False
        self._persist()
        self.recorder.sync(self.settings.cameras, self.settings.recording)
        self._sync_record_button()
        if self.stack.currentIndex() == 3:
            self.settings_page.load(self.settings)

    def _recording_requested(self) -> bool:
        if self.recorder.force_stop:
            return False
        if self.settings.recording.mode != "off":
            return True
        return any(self.recorder.is_recording(camera.id) for camera in self.settings.cameras)

    def _sync_record_button(self) -> None:
        active = self._recording_requested() or any(
            self.recorder.is_recording(camera.id) for camera in self.settings.cameras
        )
        self.btn_record.setChecked(active)
        self.btn_record.setText("Остановить запись" if active else "Запись")
        if self._tray is not None:
            self._tray.set_recording(active)

    def _sync_remote(self) -> None:
        if self.settings.remote_enabled:
            from nvr.users import load_users

            if not load_users():
                log.warning("Сервер телефона не запущен: сначала создайте пользователя программы")
                self.remote.stop()
            else:
                if not self.settings.remote_token:
                    self.settings.remote_token = new_pair_token()
                    self._persist()
                try:
                    self.remote.start(self.settings.remote_port, self.settings.remote_token)
                except OSError:
                    log.exception("Не удалось запустить сервер телефона")
                    self.remote.stop()
        else:
            self.remote.stop()
        self.settings_page.show_pairing(self.settings.remote_token, self.settings.remote_port)

    def _persist(self) -> None:
        if self.demo:
            return
        save_settings(self.settings)

    def save_settings_page(self) -> None:
        if not self._require(PERM_SETTINGS):
            return
        self.settings_page.apply_to(self.settings)
        notify = dict(self.settings.notify or {})
        keep = dict(getattr(self.settings, "_notify_keep", {}) or {})
        for key in ("telegram_token", "vk_token"):
            if str(notify.get(key) or ""):
                keep.pop(key, None)
        self.settings._notify_keep = keep
        self.recorder.notify_settings = NotifySettings.from_dict(self.settings.notify)
        self.recorder.notifier.bind_settings(self.recorder.notify_settings)
        self._sync_remote()
        self.recorder.force_stop = self.settings.recording.mode == "off"
        if self.settings.recording.mode != "off":
            self._record_mode_before_stop = self.settings.recording.mode
        self._persist()
        apply_process_priority(self.settings.raise_process_priority)
        try:
            set_autostart(self.settings.autostart)
        except OSError:
            log.exception("Не удалось изменить автозапуск Windows")
        self._apply_quit_policy()
        self.recorder.sync(self.settings.cameras, self.settings.recording)
        self._sync_record_button()
        self.recorder.enforce_storage()
        self._apply_tile_flags()
        self._refresh_archive_usage(force=True)
        self.settings_page.reload_users()
        if auth_enabled() and self.current_user is None:
            self.ensure_unlocked()
        else:
            self.apply_access()
        QMessageBox.information(self, S.TAB_SETTINGS, S.SETTINGS_SAVED)

    def _update_stats(self) -> None:
        self.lbl_cpu.setText(f"ЦП: {cpu_percent():.0f}%")
        self.lbl_ram.setText(f"ОЗУ: {process_ram_mb():.0f} МБ")
        self.clock_label.setText(datetime.now().strftime("%H:%M:%S"))
        online = 0
        for camera in self.settings.cameras:
            stream = self.streams.get(camera.id)
            if stream and stream.status == "live":
                online += 1
        self.chip_online.setText(f"● {online} онлайн")
        self._restart_dead_streams()
        if self._runtime_started:
            self.recorder.start()
        recording = any(self.recorder.is_recording(camera.id) for camera in self.settings.cameras)
        summary = self.recorder.health_summary()
        self.chip_rec.setText(f"● {summary}")
        self.chip_rec.setVisible(self._recording_requested() or recording)
        self._refresh_archive_usage()
        self._sync_record_button()
        self._show_recording_errors()

    def _show_recording_errors(self) -> None:
        if not self._recording_requested():
            self._last_recording_error = ""
            return
        errors = self.recorder.recording_errors()
        if not errors:
            self._last_recording_error = ""
            return
        text = "Запись не идёт: " + errors[0]
        if text != self._last_recording_error:
            log.warning("%s", text)
            self._last_recording_error = text
        self.statusBar().showMessage(text, 4000)

    def _refresh_notify_status(self) -> None:
        if self.stack.currentIndex() == 3:
            self.settings_page.set_notify_status(self.recorder.notifier.status_text())

    def _restart_dead_streams(self) -> None:
        if not self._runtime_started:
            return
        for camera in self.settings.cameras:
            stream = self.streams.get(camera.id)
            if stream is None:
                continue
            for decoder in list(stream.decoders.values()):
                if not decoder.is_alive() and decoder.status != "stopped":
                    log.warning("Поток %s остановился, запускаю снова", decoder.name)
                    decoder.start()

    def _refresh_archive_usage(self, force: bool = False) -> None:
        now = datetime.now().timestamp()
        if not force and now - self._usage_checked_at < 5:
            return
        if getattr(self, "_usage_busy", False):
            return
        self._usage_checked_at = now
        self._usage_busy = True
        path = self.settings.recording.storage_path
        quota = float(self.settings.recording.max_archive_gb or 50)

        def _work() -> None:
            try:
                used_bytes = archive_usage_bytes(Path(path)) if path else 0
                self.bridge.usageReady.emit(int(used_bytes), quota)
            except Exception:
                log.exception("Не удалось посчитать объём архива")
                self.bridge.usageFailed.emit()

        import threading

        threading.Thread(target=_work, name="archive-usage", daemon=True).start()

    def _archive_usage_failed(self) -> None:
        self._usage_busy = False

    def _apply_archive_usage(self, used_bytes: int, quota: float) -> None:
        self._usage_busy = False
        used_bytes = max(0, int(used_bytes or 0))
        used = used_bytes / (1024 ** 3)
        text = format_archive_usage(used_bytes, quota)
        self.lbl_disk.setText(text)
        percent = 0 if quota <= 0 else min(100, int(used / quota * 100))
        self.archive_bar.setValue(percent)
        if self.stack.currentIndex() == 3:
            self.settings_page.usage_label.setText(text)

    def _camera_recording_on(self, camera: Camera) -> bool:
        if camera.records_per_channel():
            return any(
                channel_record_mode(camera, channel.index, self.settings.recording.mode) != "off"
                for channel in camera.channels()
            )
        if camera.recording_mode and camera.recording_mode != "inherit":
            return camera.recording_mode != "off"
        return self.settings.recording.mode != "off"

    def _channel_recording_on(self, camera: Camera, index: int) -> bool:
        if camera.records_per_channel():
            return channel_record_mode(camera, index, self.settings.recording.mode) != "off"
        return self._camera_recording_on(camera)

    def _toggle_channel_record(self, camera: Camera, index: int) -> None:
        if not self._require(PERM_RECORD):
            return
        if not camera.records_per_channel():
            self._toggle_camera_record(camera)
            return
        modes = list(camera.channel_record_modes)
        while len(modes) < len(camera.channels()):
            modes.append("inherit")
        if self._channel_recording_on(camera, index):
            modes[index] = "off"
        else:
            modes[index] = "continuous"
            self.recorder.force_stop = False
        camera.channel_record_modes = modes
        self._persist()
        self.recorder.sync(self.settings.cameras, self.settings.recording)
        self._sync_record_button()

    def _set_record_layout(self, camera: Camera, layout: str) -> None:
        camera.record_layout = layout if camera.split_mode != SPLIT_NONE else RECORD_WHOLE
        self._persist()
        self.recorder.sync(self.settings.cameras, self.settings.recording)
        self._refresh_all()

    def _set_channel_record_stream(self, camera: Camera, index: int, preference: str) -> None:
        streams = list(camera.channel_record_streams)
        while len(streams) <= index:
            streams.append(STREAM_MAIN)
        streams[index] = preference
        camera.channel_record_streams = streams
        self._persist()
        self.recorder.sync(self.settings.cameras, self.settings.recording)

    def _set_channel_stream(self, camera: Camera, indexes: list[int], preference: str) -> None:
        streams = list(camera.channel_streams)
        count = max(len(camera.channels()), max(indexes, default=-1) + 1)
        while len(streams) < count:
            streams.append(STREAM_AUTO)
        for index in indexes:
            streams[index] = preference
        camera.channel_streams = streams
        self._persist()
        self._refresh_all()
        self._start_streams()

    def _rename_camera(self, camera: Camera) -> None:
        text, ok = QInputDialog.getText(self, "Переименовать", "Имя камеры:", text=camera.name)
        if not ok:
            return
        name = text.strip()
        if not name:
            return
        camera.name = name
        if camera.split_mode == SPLIT_NONE:
            camera.channel_names = [name]
        self._persist()
        self._refresh_all()

    def _rename_channel(self, camera: Camera, channel_key: str) -> None:
        _camera, channel = self.channel_by_key(channel_key)
        if channel is None:
            return
        if camera.split_mode == SPLIT_NONE:
            self._rename_camera(camera)
            return
        text, ok = QInputDialog.getText(self, "Переименовать", "Имя канала:", text=channel.name)
        if not ok:
            return
        name = text.strip()
        if not name:
            return
        names = list(camera.channel_names)
        while len(names) < len(camera.channels()):
            names.append("")
        names[channel.index] = name
        camera.channel_names = names
        self._persist()
        self._refresh_all()

    def _toggle_camera_record(self, camera: Camera) -> None:
        if not self._require(PERM_RECORD):
            return
        if camera.records_per_channel():
            count = len(camera.channels())
            if self._camera_recording_on(camera):
                camera.channel_record_modes = ["off"] * count
            else:
                camera.channel_record_modes = ["inherit"] * count
                if self.settings.recording.mode == "off" and camera.recording_mode in ("", "inherit", "off"):
                    camera.recording_mode = "continuous"
                self.recorder.force_stop = False
        elif self._camera_recording_on(camera):
            camera.recording_mode = "off"
        elif self.settings.recording.mode == "off":
            camera.recording_mode = "continuous"
        else:
            camera.recording_mode = "inherit"
        self._persist()
        self.recorder.sync(self.settings.cameras, self.settings.recording)
        self.btn_record.setChecked(any(self._camera_recording_on(item) for item in self.settings.cameras))

    def _add_stream_menu(self, menu: QMenu, camera: Camera, indexes: list[int]) -> None:
        stream_menu = menu.addMenu("Поток")
        stream_menu.setToolTip(STREAM_TOOLTIP)
        current = STREAM_AUTO
        channels = camera.channels()
        prefs = {channels[i].stream for i in indexes if 0 <= i < len(channels)}
        if len(prefs) == 1:
            current = next(iter(prefs))
        choices = (
            (STREAM_AUTO, "Авто"),
            (STREAM_MAIN, "Основной"),
            (STREAM_SUB, "Дополнительный"),
        )
        for value, label in choices:
            action = stream_menu.addAction(label)
            action.setCheckable(True)
            action.setChecked(current == value)
            action.setToolTip(STREAM_TOOLTIP)
            action.triggered.connect(
                lambda _checked=False, pref=value: self._set_channel_stream(camera, indexes, pref)
            )

    def _tile_context_menu(self, channel_key: str, global_pos) -> None:
        camera, channel = self.channel_by_key(channel_key)
        if not camera or not channel:
            return
        self._select_channel(channel_key)
        menu = QMenu(self)
        menu.setToolTipsVisible(True)
        rename = menu.addAction("Переименовать")
        rename.triggered.connect(lambda: self._rename_channel(camera, channel_key))
        self._add_stream_menu(menu, camera, [channel.index])
        menu.addSeparator()
        snap = menu.addAction("Снимок")
        snap.triggered.connect(self.take_snapshot)
        record_on = self._channel_recording_on(camera, channel.index)
        record = menu.addAction("Запись выкл" if record_on else "Запись вкл")
        record.triggered.connect(lambda: self._toggle_channel_record(camera, channel.index))
        if camera.split_mode != SPLIT_NONE:
            self._add_record_layout_menu(menu, camera)
            if camera.records_per_channel():
                self._add_record_stream_menu(menu, camera, channel.index)
        enlarged = self.grid.enlarged_key == channel_key
        full = menu.addAction("Вернуть сетку" if enlarged else "Открыть на весь экран")
        full.triggered.connect(lambda: self._toggle_enlarge(channel_key) if enlarged else self._open_enlarged(channel_key))
        stamp = menu.addAction("Показывать время")
        stamp.setCheckable(True)
        stamp.setChecked(self.settings.show_tile_timestamp)
        stamp.triggered.connect(self._toggle_timestamp_overlay)
        menu.exec(global_pos)

    def _tree_context_menu(self, kind: str, camera_id: str, channel_key: str, global_pos) -> None:
        camera = self.camera_by_id(camera_id)
        if not camera:
            return
        if channel_key:
            self._select_channel(channel_key)
        menu = QMenu(self)
        menu.setToolTipsVisible(True)
        if kind == "camera":
            rename = menu.addAction("Переименовать")
            rename.triggered.connect(lambda: self._rename_camera(camera))
            indexes = [channel.index for channel in camera.channels()]
        else:
            rename = menu.addAction("Переименовать")
            rename.triggered.connect(lambda: self._rename_channel(camera, channel_key))
            _camera, channel = self.channel_by_key(channel_key)
            indexes = [channel.index] if channel else [0]
        self._add_stream_menu(menu, camera, indexes)
        menu.addSeparator()
        if channel_key:
            snap = menu.addAction("Снимок")
            snap.triggered.connect(self.take_snapshot)
        if channel_key and camera.records_per_channel():
            _camera, channel = self.channel_by_key(channel_key)
            index = channel.index if channel else 0
            record_on = self._channel_recording_on(camera, index)
            record = menu.addAction("Запись выкл" if record_on else "Запись вкл")
            record.triggered.connect(lambda: self._toggle_channel_record(camera, index))
            self._add_record_stream_menu(menu, camera, index)
        else:
            record_on = self._camera_recording_on(camera)
            record = menu.addAction("Запись выкл" if record_on else "Запись вкл")
            record.triggered.connect(lambda: self._toggle_camera_record(camera))
        if camera.split_mode != SPLIT_NONE:
            self._add_record_layout_menu(menu, camera)
        if channel_key:
            enlarged = self.grid.enlarged_key == channel_key
            full = menu.addAction("Вернуть сетку" if enlarged else "Открыть на весь экран")
            full.triggered.connect(
                lambda: self._toggle_enlarge(channel_key) if enlarged else self._open_enlarged(channel_key)
            )
        menu.exec(global_pos)

    def _add_record_layout_menu(self, menu: QMenu, camera: Camera) -> None:
        layout_menu = menu.addMenu("Запись кадра")
        layout_menu.setToolTip(RECORD_CPU_HINT)
        whole = layout_menu.addAction("Весь кадр без перекодирования")
        whole.setCheckable(True)
        whole.setChecked(not camera.records_per_channel())
        whole.setToolTip(RECORD_CPU_HINT)
        whole.triggered.connect(lambda: self._set_record_layout(camera, RECORD_WHOLE))
        channels = layout_menu.addAction("Отдельные каналы")
        channels.setCheckable(True)
        channels.setChecked(camera.records_per_channel())
        channels.setToolTip(RECORD_CPU_HINT)
        channels.triggered.connect(lambda: self._set_record_layout(camera, RECORD_CHANNELS))

    def _add_record_stream_menu(self, menu: QMenu, camera: Camera, index: int) -> None:
        stream_menu = menu.addMenu("Поток записи")
        stream_menu.setToolTip(RECORD_CPU_HINT)
        streams = list(camera.channel_record_streams)
        current = streams[index] if index < len(streams) else STREAM_MAIN
        for value, label in ((STREAM_MAIN, "Основной"), (STREAM_SUB, "Дополнительный")):
            action = stream_menu.addAction(label)
            action.setCheckable(True)
            action.setChecked(current == value)
            action.setToolTip(RECORD_CPU_HINT)
            action.triggered.connect(
                lambda _checked=False, pref=value: self._set_channel_record_stream(camera, index, pref)
            )

    def _toggle_timestamp_overlay(self, checked: bool) -> None:
        self.settings.show_tile_timestamp = bool(checked)
        self.settings_page.show_timestamp.setChecked(self.settings.show_tile_timestamp)
        self._persist()
        self._apply_tile_flags()

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Escape and self.grid.enlarged_key:
            self.grid.restore()
            self._start_streams()
            return
        super().keyPressEvent(event)

    def _setup_tray(self) -> None:
        if os.environ.get("QT_QPA_PLATFORM") == "offscreen":
            self._apply_quit_policy()
            return
        if not TrayController.available():
            self._apply_quit_policy()
            return
        tray = TrayController(self)
        tray.action_open.triggered.connect(self.restore_from_tray)
        tray.action_record.triggered.connect(self.toggle_record)
        tray.action_lock.triggered.connect(self.lock_session)
        tray.action_quit.triggered.connect(self.request_quit)
        tray.show()
        tray.set_recording(self._recording_requested())
        self._tray = tray
        self._apply_quit_policy()

    def _tray_ready(self) -> bool:
        return self._tray is not None and self._tray.is_visible()

    def _apply_quit_policy(self) -> None:
        app = QApplication.instance()
        if app is None:
            return
        hide = bool(self.settings.close_to_tray and self._tray_ready() and not self._force_quit)
        app.setQuitOnLastWindowClosed(not hide)

    def hide_to_tray(self) -> None:
        if auth_enabled():
            self.locked = True
        self.hide()
        if self._tray is not None:
            self._tray.set_recording(self._recording_requested())

    def restore_from_tray(self) -> None:
        if not self.ensure_unlocked():
            return
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def lock_session(self) -> None:
        if not auth_enabled():
            return
        self.locked = True
        self.current_user = None
        self.apply_access()
        self.hide_to_tray()

    def set_user(self, user: User | None) -> None:
        self.current_user = user
        self.locked = False
        self.apply_access()

    def can(self, permission: str) -> bool:
        if not auth_enabled():
            return True
        if self.locked or self.current_user is None:
            return False
        return role_allows(self.current_user.role, permission)

    def _require(self, permission: str) -> bool:
        if self.can(permission):
            return True
        QMessageBox.warning(self, "Доступ", "Недостаточно прав для этого действия.")
        return False

    def apply_access(self) -> None:
        cameras = self.can(PERM_CAMERAS)
        settings = self.can(PERM_SETTINGS)
        record = self.can(PERM_RECORD)
        export = self.can(PERM_ARCHIVE_EXPORT)
        self.btn_discover.setEnabled(cameras)
        self.btn_add.setEnabled(cameras)
        self.devices.set_editable(cameras)
        self.settings_page.setEnabled(settings)
        self.settings_page.btn_save.setEnabled(settings)
        self.settings_page.set_users_enabled(settings)
        self.btn_record.setEnabled(record)
        self.playback.set_export_enabled(export)
        if self._tray is not None:
            self._tray.action_record.setEnabled(record)
            self._tray.action_lock.setEnabled(auth_enabled())
        self._update_ptz_panel()
        if self.current_user is not None:
            role = ROLE_LABELS.get(self.current_user.role, self.current_user.role)
            self.setWindowTitle(f"{S.APP_TITLE} — {self.current_user.username} ({role})")
        else:
            self.setWindowTitle(S.APP_TITLE)

    def ensure_unlocked(self) -> bool:
        if not auth_enabled():
            self.locked = False
            return True
        if not self.locked and self.current_user is not None:
            return True
        dialog = LoginDialog(self if self.isVisible() else None, unlock=True)
        if dialog.exec() != dialog.DialogCode.Accepted or dialog.user is None:
            return False
        self.set_user(dialog.user)
        return True

    def request_quit(self) -> None:
        if auth_enabled() and (self.locked or self.current_user is None):
            if not self.ensure_unlocked():
                return
        self._force_quit = True
        self._apply_quit_policy()
        self.close()
        app = QApplication.instance()
        if app is not None:
            app.quit()

    def _should_hide_to_tray(self) -> bool:
        if self._force_quit or getattr(self, "_closing", False):
            return False
        if os.environ.get("QT_QPA_PLATFORM") == "offscreen":
            return False
        return bool(self.settings.close_to_tray and self._tray_ready())

    def closeEvent(self, event) -> None:  # noqa: N802
        if getattr(self, "_closing", False):
            event.accept()
            return
        if self._should_hide_to_tray():
            event.ignore()
            self.hide_to_tray()
            return
        self._closing = True
        if self._tray is not None:
            self._tray.hide()
        self.hide()
        self.stats_timer.stop()
        self.frame_timer.stop()
        arm_exit_watchdog(3.0)
        self.remote.stop()
        self.presenter.request_stop()
        self.streams.request_stop_all()
        self.recorder.request_shutdown()
        for worker in (self._probe_worker, self._update_worker, self._ptz_worker):
            if worker is not None and worker.isRunning():
                worker.requestInterruption()
                worker.wait(200)
        try:
            self._persist()
        except Exception:
            log.exception("Не удалось сохранить настройки при выходе")
        try:
            self.playback.stop()
        except Exception:
            log.exception("Не удалось закрыть архив")
        self.presenter.stop(timeout=0.4)
        self.streams.stop_all(timeout=0.8)
        self.recorder.shutdown(wait_s=1.5)
        release_single_instance()
        event.accept()
        super().closeEvent(event)


class WindowHub(RemoteHub):
    def __init__(self, window: "MainWindow") -> None:
        self.window = window

    def channels(self) -> list[dict]:
        items = []
        for camera in self.window.settings.cameras:
            for channel in camera.channels():
                items.append(
                    {
                        "key": channel.key,
                        "name": channel.name,
                        "camera_id": camera.id,
                        "camera": camera.name,
                        "ptz": bool(camera.ptz_supported),
                    }
                )
        return items

    def live_jpeg(self, channel_key: str) -> bytes | None:
        import cv2

        for camera in self.window.settings.cameras:
            for channel in camera.channels():
                if channel.key != channel_key:
                    continue
                stream = self.window.streams.get(camera.id)
                if stream is None:
                    stream = self.window.streams.ensure(camera, {"sub"})
                frame = stream.latest_frame("sub")
                if frame is None:
                    frame = stream.latest_frame()
                if frame is None:
                    return None
                cropped = crop_frame(frame, channel.crop)
                ok, encoded = cv2.imencode(".jpg", cropped)
                return encoded.tobytes() if ok else None
        return None

    def archive_items(self, channel_key: str, date_key: str) -> list[dict]:
        from nvr.archive.timeline import load_day_segments, segments_for_channel

        camera = None
        channel = None
        for item in self.window.settings.cameras:
            for candidate in item.channels():
                if candidate.key == channel_key:
                    camera = item
                    channel = candidate
        if camera is None or channel is None or not date_key:
            return []
        day = datetime.strptime(date_key, "%Y-%m-%d")
        storage = Path(self.window.settings.recording.storage_path)
        loaded = load_day_segments(storage, day)
        split = len(camera.channels()) > 1
        segments = segments_for_channel(loaded, camera.id, channel.index, split=split)
        return [
            {
                "channel": channel_key,
                "started_at": segment.started_at.isoformat(timespec="seconds"),
                "ended_at": segment.ended_at.isoformat(timespec="seconds"),
                "kind": segment.kind,
            }
            for segment in segments
        ]

    def events(self, limit: int = 100) -> list[dict]:
        from nvr.events import event_id, load_events

        items = []
        for event in load_events(limit=limit):
            row = event.to_dict()
            row["id"] = event_id(event)
            items.append(row)
        return items

    def event_jpeg(self, wanted: str) -> bytes | None:
        from nvr.events import event_id, load_events

        for event in load_events(limit=400):
            if event_id(event) != wanted or not event.snapshot:
                continue
            path = Path(event.snapshot)
            from nvr.events import allowed_snapshot_path

            if allowed_snapshot_path(path):
                return path.read_bytes()
        return None

    def recording_enabled(self) -> bool:
        return self.window._recording_requested()

    def set_recording(self, enabled: bool) -> None:
        window = self.window
        if enabled == window._recording_requested():
            return
        if enabled:
            restore = window._record_mode_before_stop if window._record_mode_before_stop != "off" else "continuous"
            window.settings.recording.mode = restore
            window.recorder.force_stop = False
        else:
            if window.settings.recording.mode != "off":
                window._record_mode_before_stop = window.settings.recording.mode
            window.settings.recording.mode = "off"
            window.recorder.force_stop = True
        window._persist()
        window.recorder.sync(window.settings.cameras, window.settings.recording)
        window._sync_record_button()


    def ptz(self, camera_id: str, action: str, pan: float, tilt: float, zoom: float) -> None:
        camera = self.window.camera_by_id(camera_id)
        if camera is None or not camera.ptz_supported:
            raise RuntimeError("PTZ недоступен")
        client = OnvifClient(camera.host, camera.port, camera.username, camera.password, camera.onvif_path)
        if action == "move":
            client.continuous_move(pan, tilt, zoom)
        else:
            client.stop()

    def export_clip(self, channel_key: str, start: datetime, end: datetime, dest: Path) -> None:
        from nvr.archive.export import export_interval
        from nvr.archive.timeline import load_day_segments, segments_for_channel

        camera = None
        channel = None
        for item in self.window.settings.cameras:
            for candidate in item.channels():
                if candidate.key == channel_key:
                    camera = item
                    channel = candidate
        if camera is None or channel is None:
            raise RuntimeError("Канал не найден")
        storage = Path(self.window.settings.recording.storage_path)
        loaded = load_day_segments(storage, start, range_start=start, range_end=end)
        if end.date() != start.date():
            loaded.extend(load_day_segments(storage, end, range_start=start, range_end=end))
        split = len(camera.channels()) > 1
        segments = segments_for_channel(loaded, camera.id, channel.index, split=split)
        export_interval(segments, start, end, dest)

