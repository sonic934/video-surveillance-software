"""Главное окно: вкладки, дерево камер, сетка, PTZ, архив и настройки."""

from __future__ import annotations

import logging
from datetime import datetime
from pathlib import Path

import cv2
from PySide6.QtCore import QObject, Qt, QThread, QTimer, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from nvr.config import save_settings
from nvr.models import AppSettings, Camera
from nvr.onvif.client import OnvifClient, OnvifError
from nvr.recorder.recorder import RecorderService
from nvr.streams.crop import crop_frame
from nvr.streams.manager import StreamManager
from nvr.sysinfo import cpu_percent, disk_free_gb, process_ram_mb
from nvr.ui.camera_dialog import CameraDialog
from nvr.ui.camera_tree import CameraTree
from nvr.ui.devices_page import DevicesPage
from nvr.ui.discovery_dialog import DiscoveryDialog
from nvr.ui.live_grid import LiveGrid
from nvr.ui.playback_widget import PlaybackWidget
from nvr.ui.ptz_panel import PtzPanel
from nvr.ui.settings_page import SettingsPage
from nvr.ui.update_dialog import CheckWorker, offer_update
from nvr.ui import strings as S

log = logging.getLogger(__name__)


class FrameBridge(QObject):
    frameReady = Signal(str, object)
    statusReady = Signal(str, str)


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
                timeout=8.0,
            )
            client.connect()
            client.apply_to_camera(self.camera)
        except Exception as exc:
            self.failed.emit(str(exc))
            return
        self.finished_ok.emit(self.camera)


class MainWindow(QMainWindow):
    def __init__(self, settings: AppSettings, demo: bool = False) -> None:
        super().__init__()
        self.settings = settings
        self.demo = demo
        self.setWindowTitle(S.APP_TITLE)
        self.resize(1280, 760)
        self.streams = StreamManager()
        self.recorder = RecorderService(settings.recording)
        self.bridge = FrameBridge()
        self.bridge.statusReady.connect(self._on_status_ui)
        self.selected_channel_key = settings.selected_channel_key
        self.selected_camera_id = settings.selected_camera_id
        self.motion_flags: dict[str, float] = {}
        self._ptz_client: OnvifClient | None = None
        self._update_worker: CheckWorker | None = None
        self._update_manual = False
        self._probe_worker: ProbeWorker | None = None
        self._probe_then_add = False
        self._runtime_started = False

        root = QWidget()
        self.setCentralWidget(root)
        outer = QVBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(self._build_topbar())
        self.stack = QStackedWidget()
        outer.addWidget(self.stack, 1)
        self.stack.addWidget(self._build_live_page())
        self.playback = PlaybackWidget()
        self.stack.addWidget(self.playback)
        self.devices = DevicesPage()
        self.stack.addWidget(self.devices)
        self.settings_page = SettingsPage()
        self.stack.addWidget(self.settings_page)

        self.devices.addRequested.connect(self.add_camera)
        self.devices.discoverRequested.connect(self.discover_cameras)
        self.devices.editRequested.connect(self.edit_camera)
        self.devices.deleteRequested.connect(self.delete_camera)
        self.devices.connectRequested.connect(self.connect_camera)
        self.settings_page.btn_save.clicked.connect(self.save_settings_page)
        self.settings_page.checkUpdatesRequested.connect(lambda: self.check_for_updates(manual=True))
        self.settings_page.load(settings)

        self.stats_timer = QTimer(self)
        self.stats_timer.timeout.connect(self._update_stats)
        self.stats_timer.start(1000)
        self.frame_timer = QTimer(self)
        self.frame_timer.timeout.connect(self._poll_frames)
        self.frame_timer.start(80)
        cpu_percent()
        self._refresh_all()

    def start_runtime(self) -> None:
        """Фоновые службы после показа окна: запись, потоки, статистика диска."""
        if self._runtime_started:
            return
        self._runtime_started = True
        self.recorder.start()
        if self.settings.auto_connect or self.demo:
            self._start_streams()
        self._update_stats()

    def schedule_startup_update_check(self) -> None:
        if self.demo or not self.settings.check_updates:
            return
        QTimer.singleShot(1500, lambda: self.check_for_updates(manual=False))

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
        self.tab_group = QButtonGroup(self)
        self.tab_group.setExclusive(True)
        tabs = [
            ("Просмотр", 0),
            ("Архив", 1),
            ("Камеры", 2),
            ("Настройки", 3),
        ]
        self.tab_buttons: list[QPushButton] = []
        for text, index in tabs:
            btn = QPushButton(text)
            btn.setObjectName("TabButton")
            btn.setCheckable(True)
            btn.clicked.connect(lambda _=False, i=index: self._show_tab(i))
            self.tab_group.addButton(btn, index)
            layout.addWidget(btn)
            self.tab_buttons.append(btn)
        self.tab_buttons[0].setChecked(True)
        layout.addStretch(1)
        return bar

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
        self.grid.channelActivated.connect(self._enlarge_channel)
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
        self.btn_record = QPushButton("Запись")
        self.btn_record.setObjectName("ActionButton")
        self.btn_record.setCheckable(True)
        self.btn_snapshot.clicked.connect(self.take_snapshot)
        self.btn_record.clicked.connect(self.toggle_record)
        bottom_layout.addWidget(self.btn_snapshot)
        bottom_layout.addWidget(self.btn_record)
        bottom_layout.addStretch(1)
        self.lbl_cpu = QLabel("ЦП: —")
        self.lbl_ram = QLabel("ОЗУ: —")
        self.lbl_disk = QLabel("Диск: —")
        for lbl in (self.lbl_cpu, self.lbl_ram, self.lbl_disk):
            lbl.setObjectName("StatLabel")
            bottom_layout.addWidget(lbl)
        layout.addWidget(bottom)
        return page

    def _show_tab(self, index: int) -> None:
        self.stack.setCurrentIndex(index)
        if index == 1:
            self.playback.set_context(self.settings.cameras, self.settings.recording.storage_path)
        if index == 2:
            self.devices.set_cameras(self.settings.cameras)
        if index == 3:
            self.settings_page.load(self.settings)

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
        self.grid.set_layout_size(self.settings.layout)
        self.grid.set_channels(self.settings.cameras)
        if not self.selected_channel_key:
            channels = []
            for camera in self.settings.cameras:
                channels.extend(camera.channels())
            if channels:
                self.selected_channel_key = channels[0].key
                self.selected_camera_id = channels[0].camera_id
        self.tree.set_cameras(self.settings.cameras, self.selected_channel_key)
        self.devices.set_cameras(self.settings.cameras)
        self.grid.selected_key = self.selected_channel_key
        self._update_ptz_panel()
        self.btn_record.setChecked(self.settings.recording.mode != "off")

    def _start_streams(self) -> None:
        quality = {}
        enlarged = self.grid.enlarged_key
        for camera in self.settings.cameras:
            if not camera.enabled:
                continue
            q = "sub"
            if enlarged and enlarged.startswith(camera.id + ":"):
                q = "main"
            quality[camera.id] = q
            stream = self.streams.ensure(camera, q)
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

    def _on_status_thread(self, camera_id: str, status: str) -> None:
        self.bridge.statusReady.emit(camera_id, status)

    def _poll_frames(self) -> None:
        if self.stack.currentIndex() != 0:
            return
        for camera in self.settings.cameras:
            stream = self.streams.get(camera.id)
            if stream is None:
                continue
            frame = stream.latest_frame()
            if frame is None:
                continue
            self._render_camera_frame(camera, frame)

    def _render_camera_frame(self, camera: Camera, frame) -> None:
        fired = self.recorder.on_frame(camera.id, frame)
        now = datetime.now().timestamp()
        for key in fired:
            self.motion_flags[key] = now + 2.0
        recording = self.recorder.is_recording(camera.id)
        if self.demo and camera.recording_mode == "continuous":
            recording = True
        for channel in camera.channels():
            tile = self.grid.tile(channel.key)
            if tile is None:
                continue
            cropped = crop_frame(frame, channel.crop)
            tile.title = channel.name
            tile.recording = recording
            tile.motion = self.motion_flags.get(channel.key, 0) > now
            tile.status = ""
            tile.set_frame(cropped)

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

    def _enlarge_channel(self, key: str) -> None:
        self._select_channel(key)
        camera, _channel = self.channel_by_key(key)
        quality = {}
        for cam in self.settings.cameras:
            quality[cam.id] = "main" if camera and cam.id == camera.id and self.grid.enlarged_key else "sub"
        if not self.grid.enlarged_key:
            quality = {cam.id: "sub" for cam in self.settings.cameras}
        self.streams.sync(self.settings.cameras, quality)
        for cam in self.settings.cameras:
            stream = self.streams.get(cam.id)
            if stream and not stream._bound:
                stream.add_status_listener(self._on_status_thread)
                stream._bound = True

    def _set_layout(self, size: int) -> None:
        self.settings.layout = size
        self.grid.set_layout_size(size)
        self._persist()
        self._start_streams()

    def _update_ptz_panel(self) -> None:
        camera = self.camera_by_id(self.selected_camera_id)
        enabled = bool(camera and camera.ptz_supported)
        self.ptz.set_enabled_ptz(enabled)
        if enabled and camera and camera.host and camera.host != "demo":
            try:
                self._ptz_client = OnvifClient(
                    camera.host, camera.port, camera.username, camera.password, camera.onvif_path
                )
                self._ptz_client.connect()
                self.ptz.set_presets(self._ptz_client.get_presets())
            except Exception:
                log.debug("PTZ недоступен для %s", camera.name, exc_info=True)
        elif enabled and camera and camera.host == "demo":
            from nvr.models import PtzPreset

            self.ptz.set_presets([PtzPreset("1", "Двор"), PtzPreset("2", "Калитка")])
            self._ptz_client = None
        else:
            self._ptz_client = None
            self.ptz.set_presets([])

    def _ptz_move(self, pan: float, tilt: float, zoom: float) -> None:
        if self.demo:
            return
        if not self._ptz_client:
            return
        try:
            self._ptz_client.continuous_move(pan, tilt, zoom)
        except OnvifError as exc:
            self.statusBar().showMessage(str(exc), 4000)

    def _ptz_stop(self) -> None:
        if self.demo or not self._ptz_client:
            return
        try:
            self._ptz_client.stop()
        except OnvifError:
            pass

    def _ptz_goto(self, token: str) -> None:
        if self.demo or not self._ptz_client:
            return
        try:
            self._ptz_client.goto_preset(token)
        except OnvifError as exc:
            QMessageBox.warning(self, S.PTZ, str(exc))

    def _ptz_set(self, name: str) -> None:
        if self.demo or not self._ptz_client:
            return
        try:
            self._ptz_client.set_preset(name)
            self._ptz_refresh()
        except OnvifError as exc:
            QMessageBox.warning(self, S.PTZ, str(exc))

    def _ptz_refresh(self) -> None:
        if self.demo or not self._ptz_client:
            return
        try:
            self.ptz.set_presets(self._ptz_client.get_presets())
        except OnvifError:
            pass

    def add_camera(self) -> None:
        dialog = CameraDialog(parent=self)
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        camera = dialog.result_camera()
        if camera.host:
            self._probe_camera(camera, add_after=True)
            return
        self._finish_add_camera(camera)

    def edit_camera(self, camera_id: str) -> None:
        camera = self.camera_by_id(camera_id)
        if not camera:
            return
        dialog = CameraDialog(camera, parent=self)
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        dialog.result_camera()
        self._persist()
        self._refresh_all()
        self._start_streams()

    def delete_camera(self, camera_id: str) -> None:
        if QMessageBox.question(self, S.DELETE, S.CONFIRM_DELETE) != QMessageBox.StandardButton.Yes:
            return
        self.settings.cameras = [c for c in self.settings.cameras if c.id != camera_id]
        self.streams.stop(camera_id)
        self._persist()
        self._refresh_all()
        self._start_streams()

    def discover_cameras(self) -> None:
        dialog = DiscoveryDialog(self)
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        camera = dialog.selected_camera()
        if not camera:
            return
        self._probe_camera(camera, add_after=True)

    def connect_camera(self, camera_id: str) -> None:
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
        camera, channel = self.channel_by_key(self.selected_channel_key)
        if not camera or not channel:
            return
        stream = self.streams.get(camera.id)
        frame = stream.latest_frame() if stream else None
        if frame is None:
            QMessageBox.warning(self, S.SNAPSHOT, S.SNAPSHOT_FAIL)
            return
        cropped = crop_frame(frame, channel.crop)
        folder = Path(self.settings.snapshot_path or ".")
        folder.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        safe = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in channel.name)
        path = folder / f"{safe}_{stamp}.jpg"
        ok = cv2.imwrite(str(path), cropped)
        if ok:
            self.statusBar().showMessage(f"{S.SNAPSHOT_SAVED}: {path}", 5000)
        else:
            QMessageBox.warning(self, S.SNAPSHOT, S.SNAPSHOT_FAIL)

    def toggle_record(self) -> None:
        if self.btn_record.isChecked():
            if self.settings.recording.mode == "off":
                self.settings.recording.mode = "continuous"
        else:
            self.settings.recording.mode = "off"
        self._persist()
        self.recorder.sync(self.settings.cameras, self.settings.recording)

    def _persist(self) -> None:
        if self.demo:
            return
        save_settings(self.settings)

    def save_settings_page(self) -> None:
        self.settings_page.apply_to(self.settings)
        self._persist()
        self.recorder.sync(self.settings.cameras, self.settings.recording)
        QMessageBox.information(self, S.TAB_SETTINGS, S.SETTINGS_SAVED)

    def _update_stats(self) -> None:
        self.lbl_cpu.setText(f"ЦП: {cpu_percent():.0f}%")
        self.lbl_ram.setText(f"ОЗУ: {process_ram_mb():.0f} МБ")
        free = disk_free_gb(self.settings.recording.storage_path)
        self.lbl_disk.setText(f"Диск: {free:.0f} ГБ свободно")
        recording_any = any(self.recorder.is_recording(c.id) for c in self.settings.cameras)
        self.btn_record.setChecked(recording_any or self.settings.recording.mode != "off")

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Escape and self.grid.enlarged_key:
            self.grid.restore()
            self._start_streams()
            return
        super().keyPressEvent(event)

    def closeEvent(self, event) -> None:  # noqa: N802
        self._persist()
        self.playback.stop()
        self.streams.stop_all()
        self.recorder.shutdown()
        super().closeEvent(event)
