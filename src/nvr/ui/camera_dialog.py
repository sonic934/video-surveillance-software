"""Диалог добавления и правки камеры, включая разделение двухлинзового кадра."""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from nvr.models import (
    RECORD_CHANNELS,
    RECORD_WHOLE,
    SPLIT_CUSTOM,
    SPLIT_LEFT_RIGHT,
    SPLIT_NONE,
    SPLIT_TOP_BOTTOM,
    STREAM_MAIN,
    STREAM_SUB,
    Camera,
    CropRect,
    VisitLine,
)
from nvr.ui import strings as S


class CameraDialog(QDialog):
    audioReady = Signal(str)

    def __init__(self, camera: Camera | None = None, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Камера")
        self.camera = camera or Camera()
        self.audioReady.connect(self._set_audio_status)
        outer = QVBoxLayout(self)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        body = QWidget()
        layout = QVBoxLayout(body)
        form = QFormLayout()
        self.name = QLineEdit(self.camera.name)
        self.host = QLineEdit(self.camera.host)
        self.port = QSpinBox()
        self.port.setRange(1, 65535)
        self.port.setValue(self.camera.port or 80)
        self.username = QLineEdit(self.camera.username)
        self.password = QLineEdit(self.camera.password)
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        self.path = QLineEdit(self.camera.onvif_path or "/onvif/device_service")
        self.main_rtsp = QLineEdit(self.camera.main_rtsp)
        self.sub_rtsp = QLineEdit(self.camera.sub_rtsp)
        self.recording = QComboBox()
        self.recording.addItem("Как в общих настройках", "inherit")
        self.recording.addItem(S.RECORD_OFF, "off")
        self.recording.addItem(S.RECORD_CONTINUOUS, "continuous")
        self.recording.addItem(S.RECORD_MOTION, "motion")
        self.recording.addItem(S.RECORD_BOTH, "both")
        idx = max(0, self.recording.findData(self.camera.recording_mode))
        self.recording.setCurrentIndex(idx)
        form.addRow("Имя", self.name)
        form.addRow("IP / хост", self.host)
        form.addRow("Порт ONVIF", self.port)
        form.addRow("Логин", self.username)
        form.addRow("Пароль", self.password)
        form.addRow("Путь ONVIF", self.path)
        form.addRow("RTSP основной (необяз.)", self.main_rtsp)
        form.addRow("RTSP доп. (необяз.)", self.sub_rtsp)
        form.addRow("Запись", self.recording)
        self.record_audio = QCheckBox("Записывать звук камеры")
        self.record_audio.setChecked(bool(getattr(self.camera, "record_audio", True)))
        form.addRow(self.record_audio)
        self.audio_from_sub = QCheckBox("Брать звук из дополнительного потока")
        self.audio_from_sub.setChecked(bool(getattr(self.camera, "audio_from_sub", False)))
        form.addRow(self.audio_from_sub)
        self.audio_status = QLabel(getattr(self.camera, "audio_status", "") or "Звук ещё не проверялся")
        self.audio_status.setWordWrap(True)
        form.addRow("Звук", self.audio_status)
        self.audio_hint = QLabel(
            "У камер V380 звук в приложении не означает, что он есть в RTSP. "
            "«Record audio» в клиенте V380 пишет звук только на карту памяти. "
            "Поиск проверяет RTSP и ONVIF и прямо пишет, если дорожки в потоке нет."
        )
        self.audio_hint.setWordWrap(True)
        form.addRow(self.audio_hint)
        audio_buttons = QHBoxLayout()
        self.btn_find_audio = QPushButton("Поиск звука")
        self.btn_find_audio.clicked.connect(self._find_audio)
        self.btn_add_audio = QPushButton("Добавить звук в профиль")
        self.btn_add_audio.clicked.connect(self._add_onvif_audio)
        self.btn_add_audio.setEnabled(False)
        audio_buttons.addWidget(self.btn_find_audio)
        audio_buttons.addWidget(self.btn_add_audio)
        form.addRow(audio_buttons)
        self._audio_offer = None
        self.record_layout = QComboBox()
        self.record_layout.addItem("Весь кадр без перекодирования", RECORD_WHOLE)
        self.record_layout.addItem("Отдельные каналы", RECORD_CHANNELS)
        layout_value = self.camera.record_layout
        if self.camera.split_mode != SPLIT_NONE and layout_value not in (RECORD_WHOLE, RECORD_CHANNELS):
            layout_value = RECORD_CHANNELS
        self.record_layout.setCurrentIndex(max(0, self.record_layout.findData(layout_value)))
        form.addRow("Как писать кадр", self.record_layout)
        layout.addLayout(form)
        self.record_hint = QLabel(
            "Запись всего кадра копирует поток без перекодирования и почти не нагружает процессор. "
            "Отдельные каналы обрезают кадр и перекодируют видео: можно писать только верх, только низ или оба файла, "
            "но нагрузка выше. Аппаратный кодировщик используется, если он есть, иначе libx264. "
            "Дополнительный поток для записи канала снижает нагрузку и размер архива, качество будет ниже."
        )
        self.record_hint.setWordWrap(True)
        layout.addWidget(self.record_hint)

        layout.addWidget(QLabel("Двухлинзовая камера: один поток, кадр с двух объективов."))
        split_form = QFormLayout()
        self.split = QComboBox()
        self.split.addItem(S.SPLIT_NONE, SPLIT_NONE)
        self.split.addItem(S.SPLIT_TOP_BOTTOM, SPLIT_TOP_BOTTOM)
        self.split.addItem(S.SPLIT_LEFT_RIGHT, SPLIT_LEFT_RIGHT)
        self.split.addItem(S.SPLIT_CUSTOM, SPLIT_CUSTOM)
        self.split.setCurrentIndex(max(0, self.split.findData(self.camera.split_mode)))
        split_form.addRow("Разделение кадра", self.split)
        layout.addLayout(split_form)

        self.crops = QTableWidget(0, 5)
        self.crops.setHorizontalHeaderLabels(["Имя", "X", "Y", "Ширина", "Высота"])
        self.crops.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.crops)
        crop_btns = QHBoxLayout()
        add_btn = QPushButton("Добавить область")
        del_btn = QPushButton("Удалить область")
        add_btn.clicked.connect(self._add_crop)
        del_btn.clicked.connect(self._del_crop)
        crop_btns.addWidget(add_btn)
        crop_btns.addWidget(del_btn)
        crop_btns.addStretch(1)
        layout.addLayout(crop_btns)
        hint = QLabel("Координаты областей задаются долями кадра от 0 до 1. Поток открывается один раз.")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self._load_crops()
        self.channel_records = QTableWidget(0, 3)
        self.channel_records.setHorizontalHeaderLabels(["Канал", "Запись канала", "Поток записи"])
        self.channel_records.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.channel_records.setMinimumHeight(110)
        layout.addWidget(self.channel_records)
        self.channel_detect = QTableWidget(0, 12)
        self.channel_detect.setHorizontalHeaderLabels(
            ["Канал", "Детекция", "Люди", "Транспорт", "X", "Y", "Ширина", "Высота", "Мин. размер", "Порог людей", "Порог транспорта", "Исключение"]
        )
        self.channel_detect.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.channel_detect.setMinimumHeight(110)
        layout.addWidget(QLabel("Умная детекция по каналам. Зона и исключение задаются долями кадра канала от 0 до 1."))
        layout.addWidget(self.channel_detect)
        draw_exclude = QPushButton("Нарисовать исключение")
        draw_exclude.clicked.connect(self._draw_exclude)
        layout.addWidget(draw_exclude)
        self.channel_visit = QTableWidget(0, 8)
        self.channel_visit.setHorizontalHeaderLabels(
            ["Канал", "Журнал", "X1", "Y1", "X2", "Y2", "Внутри +", "Зона"]
        )
        self.channel_visit.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.channel_visit.setMinimumHeight(110)
        layout.addWidget(QLabel("Линия прохода: две точки у калитки или двери, доли кадра канала от 0 до 1. Кнопка «Нарисовать» открывает кадр, если он уже есть."))
        layout.addWidget(self.channel_visit)
        visit_btns = QHBoxLayout()
        draw_line = QPushButton("Нарисовать линию")
        draw_zone = QPushButton("Нарисовать зону")
        draw_line.clicked.connect(lambda: self._draw_visit("line"))
        draw_zone.clicked.connect(lambda: self._draw_visit("zone"))
        visit_btns.addWidget(draw_line)
        visit_btns.addWidget(draw_zone)
        visit_btns.addStretch(1)
        layout.addLayout(visit_btns)
        self.split.currentIndexChanged.connect(self._toggle_crops)
        self.record_layout.currentIndexChanged.connect(self._toggle_channel_records)
        self._toggle_crops()
        scroll.setWidget(body)
        outer.addWidget(scroll, 1)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Save).setText(S.SAVE)
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(S.CANCEL)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        outer.addWidget(buttons)
        screen = self.screen()
        available = screen.availableGeometry().height() if screen is not None else 720
        self.resize(640, max(420, min(720, available - 48)))
        self._start_audio_probe()

    def _set_audio_status(self, text: str) -> None:
        self.audio_status.setText(text)
        self.camera.audio_status = text
        self.btn_find_audio.setEnabled(True)
        offer = self._audio_offer
        self.btn_add_audio.setEnabled(bool(offer is not None and offer.can_add_onvif and not offer.present))
        if offer is not None and offer.present and offer.url:
            self.camera.audio_rtsp = offer.url

    def _start_audio_probe(self) -> None:
        import threading

        self._find_audio()

    def _camera_snapshot(self):
        camera = self.camera
        camera.host = self.host.text().strip() or camera.host
        camera.port = int(self.port.value())
        camera.username = self.username.text().strip()
        camera.password = self.password.text()
        camera.onvif_path = self.path.text().strip() or camera.onvif_path
        camera.main_rtsp = self.main_rtsp.text().strip()
        camera.sub_rtsp = self.sub_rtsp.text().strip()
        camera.audio_from_sub = self.audio_from_sub.isChecked()
        return camera

    def _find_audio(self) -> None:
        import threading

        camera = self._camera_snapshot()
        if not (camera.main_rtsp or camera.sub_rtsp or camera.host):
            self.audio_status.setText("В потоке нет звука: нет адреса RTSP")
            return
        self.audio_status.setText("Ищу звук в профилях ONVIF и потоках камеры…")
        self.btn_find_audio.setEnabled(False)

        def _work() -> None:
            from nvr.audio import find_camera_audio

            info = find_camera_audio(camera, camera.main_rtsp or camera.sub_rtsp)
            self._audio_offer = info
            text = info.label()
            if info.present and info.url:
                text = f"{text}. Адрес: {info.url}"
            self.audioReady.emit(text)

        threading.Thread(target=_work, name="audio-search", daemon=True).start()

    def _add_onvif_audio(self) -> None:
        offer = self._audio_offer
        if offer is None or not offer.can_add_onvif:
            return
        try:
            from nvr.audio import add_onvif_audio

            add_onvif_audio(self._camera_snapshot(), offer.profile_token, offer.encoder_token, offer.source_token)
        except Exception as exc:
            self.audio_status.setText(f"Не удалось добавить звук: {exc}")
            return
        self._find_audio()

    def _toggle_crops(self) -> None:
        custom = self.split.currentData() == SPLIT_CUSTOM
        self.crops.setEnabled(custom)
        split = self.split.currentData() != SPLIT_NONE
        self.record_layout.setEnabled(split)
        if not split:
            self.record_layout.setCurrentIndex(max(0, self.record_layout.findData(RECORD_WHOLE)))
        elif self.camera.split_mode == SPLIT_NONE and self.record_layout.currentData() == RECORD_WHOLE:
            self.record_layout.setCurrentIndex(max(0, self.record_layout.findData(RECORD_CHANNELS)))
        self._reload_channel_records()
        self._toggle_channel_records()

    def _toggle_channel_records(self) -> None:
        enabled = self.split.currentData() != SPLIT_NONE and self.record_layout.currentData() == RECORD_CHANNELS
        self.channel_records.setEnabled(enabled)
        self.record_hint.setVisible(self.split.currentData() != SPLIT_NONE)

    def _reload_channel_records(self) -> None:
        preview = Camera(
            id=self.camera.id,
            name=self.name.text().strip() or self.camera.name,
            split_mode=str(self.split.currentData()),
            custom_crops=self._read_crops() if self.split.currentData() == SPLIT_CUSTOM else list(self.camera.custom_crops),
            channel_names=list(self.camera.channel_names),
        )
        channels = preview.channels() if preview.split_mode != SPLIT_NONE else []
        self.channel_records.setRowCount(0)
        modes = list(self.camera.channel_record_modes)
        streams = list(self.camera.channel_record_streams)
        for channel in channels:
            row = self.channel_records.rowCount()
            self.channel_records.insertRow(row)
            name_item = QTableWidgetItem(channel.name)
            self.channel_records.setItem(row, 0, name_item)
            mode = QComboBox()
            mode.addItem("Как у камеры", "inherit")
            mode.addItem(S.RECORD_OFF, "off")
            mode.addItem(S.RECORD_CONTINUOUS, "continuous")
            mode.addItem(S.RECORD_MOTION, "motion")
            mode.addItem(S.RECORD_BOTH, "both")
            current_mode = modes[channel.index] if channel.index < len(modes) else "inherit"
            mode.setCurrentIndex(max(0, mode.findData(current_mode)))
            self.channel_records.setCellWidget(row, 1, mode)
            stream = QComboBox()
            stream.addItem("Основной", STREAM_MAIN)
            stream.addItem("Дополнительный", STREAM_SUB)
            current_stream = streams[channel.index] if channel.index < len(streams) else STREAM_MAIN
            stream.setCurrentIndex(max(0, stream.findData(current_stream)))
            self.channel_records.setCellWidget(row, 2, stream)
        self._reload_channel_detect(channels)
        self._reload_channel_visit(channels)

    def _load_crops(self) -> None:
        crops = self.camera.custom_crops or []
        self.crops.setRowCount(0)
        for crop in crops:
            self._append_crop_row(crop)

    def _append_crop_row(self, crop: CropRect | None = None) -> None:
        crop = crop or CropRect(0, 0, 1, 0.5, f"Канал {self.crops.rowCount() + 1}")
        row = self.crops.rowCount()
        self.crops.insertRow(row)
        values = [crop.name, f"{crop.x:.3f}", f"{crop.y:.3f}", f"{crop.w:.3f}", f"{crop.h:.3f}"]
        for col, value in enumerate(values):
            self.crops.setItem(row, col, QTableWidgetItem(value))

    def _add_crop(self) -> None:
        self._append_crop_row()

    def _del_crop(self) -> None:
        row = self.crops.currentRow()
        if row >= 0:
            self.crops.removeRow(row)

    def result_camera(self) -> Camera:
        camera = self.camera
        camera.name = self.name.text().strip() or camera.host or "Камера"
        camera.host = self.host.text().strip()
        camera.port = int(self.port.value())
        camera.username = self.username.text().strip()
        camera.password = self.password.text()
        camera.onvif_path = self.path.text().strip() or "/onvif/device_service"
        camera.main_rtsp = self.main_rtsp.text().strip()
        camera.sub_rtsp = self.sub_rtsp.text().strip()
        camera.recording_mode = str(self.recording.currentData())
        camera.record_audio = self.record_audio.isChecked()
        camera.audio_from_sub = self.audio_from_sub.isChecked()
        camera.audio_status = self.audio_status.text()
        camera.split_mode = str(self.split.currentData())
        crops = self._read_crops()
        camera.custom_crops = crops
        if camera.split_mode == SPLIT_NONE:
            camera.record_layout = RECORD_WHOLE
        else:
            camera.record_layout = str(self.record_layout.currentData() or RECORD_CHANNELS)
        names: list[str] = []
        modes: list[str] = []
        streams: list[str] = []
        for row in range(self.channel_records.rowCount()):
            item = self.channel_records.item(row, 0)
            names.append(item.text().strip() if item else "")
            mode = self.channel_records.cellWidget(row, 1)
            stream = self.channel_records.cellWidget(row, 2)
            modes.append(str(mode.currentData()) if isinstance(mode, QComboBox) else "inherit")
            streams.append(str(stream.currentData()) if isinstance(stream, QComboBox) else STREAM_MAIN)
        if camera.split_mode == SPLIT_CUSTOM and crops:
            names = [crop.name for crop in crops]
        if camera.split_mode != SPLIT_NONE:
            camera.channel_names = names
            camera.channel_record_modes = modes
            camera.channel_record_streams = streams
        self._store_channel_detect(camera)
        self._store_channel_visit(camera)
        return camera

    def _reload_channel_detect(self, channels) -> None:
        self.channel_detect.setRowCount(0)
        enabled = list(self.camera.channel_detect_enabled)
        people = list(self.camera.channel_detect_person)
        vehicles = list(self.camera.channel_detect_vehicle)
        zones = list(self.camera.channel_detect_zones)
        rows = channels or self.camera.channels()
        for channel in rows:
            row = self.channel_detect.rowCount()
            self.channel_detect.insertRow(row)
            self.channel_detect.setItem(row, 0, QTableWidgetItem(channel.name))
            for col, flags, default in (
                (1, enabled, True),
                (2, people, True),
                (3, vehicles, True),
            ):
                box = QCheckBox()
                box.setChecked(bool(flags[channel.index]) if channel.index < len(flags) else default)
                self.channel_detect.setCellWidget(row, col, box)
            zone = zones[channel.index][0] if channel.index < len(zones) and zones[channel.index] else CropRect()
            for col, value in enumerate((zone.x, zone.y, zone.w, zone.h), start=4):
                self.channel_detect.setItem(row, col, QTableWidgetItem(f"{value:.3f}"))
            sizes = list(self.camera.channel_detect_min_size)
            people_thr = list(self.camera.channel_person_confidence)
            vehicle_thr = list(self.camera.channel_vehicle_confidence)
            excluded = list(self.camera.channel_detect_exclude)
            self.channel_detect.setItem(row, 8, QTableWidgetItem(f"{(sizes[channel.index] if channel.index < len(sizes) else 0):.3f}"))
            self.channel_detect.setItem(row, 9, QTableWidgetItem(f"{(people_thr[channel.index] if channel.index < len(people_thr) else 0):.2f}"))
            self.channel_detect.setItem(row, 10, QTableWidgetItem(f"{(vehicle_thr[channel.index] if channel.index < len(vehicle_thr) else 0):.2f}"))
            skip = excluded[channel.index][0] if channel.index < len(excluded) and excluded[channel.index] else CropRect(0, 0, 0, 0)
            self.channel_detect.setItem(row, 11, QTableWidgetItem(f"{skip.x:.2f},{skip.y:.2f},{skip.w:.2f},{skip.h:.2f}"))

    def _store_channel_detect(self, camera: Camera) -> None:
        enabled: list[bool] = []
        people: list[bool] = []
        vehicles: list[bool] = []
        zones: list[list[CropRect]] = []
        sizes: list[float] = []
        people_thr: list[float] = []
        vehicle_thr: list[float] = []
        excluded: list[list[CropRect]] = []
        for row in range(self.channel_detect.rowCount()):
            enabled.append(self._checked(row, 1))
            people.append(self._checked(row, 2))
            vehicles.append(self._checked(row, 3))
            try:
                zone = CropRect(
                    x=float(self._cell(row, 4) or 0),
                    y=float(self._cell(row, 5) or 0),
                    w=float(self._cell(row, 6) or 1),
                    h=float(self._cell(row, 7) or 1),
                ).clamp()
            except ValueError:
                zone = CropRect()
            zones.append([zone])
            try:
                sizes.append(float(self._detect_cell(row, 8) or 0))
            except ValueError:
                sizes.append(0.0)
            try:
                people_thr.append(float(self._detect_cell(row, 9) or 0))
            except ValueError:
                people_thr.append(0.0)
            try:
                vehicle_thr.append(float(self._detect_cell(row, 10) or 0))
            except ValueError:
                vehicle_thr.append(0.0)
            raw = self._detect_cell(row, 11)
            parts = [part.strip() for part in raw.split(",")] if raw else []
            try:
                skip = CropRect(float(parts[0]), float(parts[1]), float(parts[2]), float(parts[3])).clamp() if len(parts) == 4 else CropRect(0, 0, 0, 0)
            except ValueError:
                skip = CropRect(0, 0, 0, 0)
            excluded.append([skip] if skip.w > 0.01 and skip.h > 0.01 else [])
        camera.channel_detect_enabled = enabled
        camera.channel_detect_person = people
        camera.channel_detect_vehicle = vehicles
        camera.channel_detect_zones = zones
        camera.channel_detect_min_size = sizes
        camera.channel_person_confidence = people_thr
        camera.channel_vehicle_confidence = vehicle_thr
        camera.channel_detect_exclude = excluded

    def _reload_channel_visit(self, channels) -> None:
        self.channel_visit.setRowCount(0)
        enabled = list(self.camera.channel_visit_enabled)
        lines = list(self.camera.channel_visit_lines)
        zones = list(self.camera.channel_visit_zones)
        rows = channels or self.camera.channels()
        for channel in rows:
            row = self.channel_visit.rowCount()
            self.channel_visit.insertRow(row)
            self.channel_visit.setItem(row, 0, QTableWidgetItem(channel.name))
            box = QCheckBox()
            box.setChecked(bool(enabled[channel.index]) if channel.index < len(enabled) else True)
            self.channel_visit.setCellWidget(row, 1, box)
            line = lines[channel.index] if channel.index < len(lines) else VisitLine()
            if not isinstance(line, VisitLine):
                line = VisitLine.from_dict(line if isinstance(line, dict) else {})
            for col, value in enumerate((line.x1, line.y1, line.x2, line.y2), start=2):
                self.channel_visit.setItem(row, col, QTableWidgetItem(f"{value:.3f}"))
            inside = QCheckBox()
            inside.setChecked(bool(line.inside_positive))
            self.channel_visit.setCellWidget(row, 6, inside)
            zone = zones[channel.index] if channel.index < len(zones) else CropRect()
            if not isinstance(zone, CropRect):
                zone = CropRect.from_dict(zone if isinstance(zone, dict) else {})
            self.channel_visit.setItem(row, 7, QTableWidgetItem(f"{zone.x:.2f},{zone.y:.2f},{zone.w:.2f},{zone.h:.2f}"))

    def _store_channel_visit(self, camera: Camera) -> None:
        enabled: list[bool] = []
        lines: list[VisitLine] = []
        zones: list[CropRect] = []
        for row in range(self.channel_visit.rowCount()):
            widget = self.channel_visit.cellWidget(row, 1)
            enabled.append(bool(widget.isChecked()) if isinstance(widget, QCheckBox) else False)
            try:
                line = VisitLine(
                    x1=float(self._visit_cell(row, 2) or 0.1),
                    y1=float(self._visit_cell(row, 3) or 0.5),
                    x2=float(self._visit_cell(row, 4) or 0.9),
                    y2=float(self._visit_cell(row, 5) or 0.5),
                    inside_positive=bool(self.channel_visit.cellWidget(row, 6).isChecked())
                    if isinstance(self.channel_visit.cellWidget(row, 6), QCheckBox)
                    else True,
                ).clamp()
            except ValueError:
                line = VisitLine()
            lines.append(line)
            raw = self._visit_cell(row, 7)
            parts = [part.strip() for part in raw.split(",")] if raw else []
            try:
                zone = CropRect(float(parts[0]), float(parts[1]), float(parts[2]), float(parts[3])).clamp() if len(parts) == 4 else CropRect()
            except ValueError:
                zone = CropRect()
            zones.append(zone)
        camera.channel_visit_enabled = enabled
        camera.channel_visit_lines = lines
        camera.channel_visit_zones = zones

    def _fresh_channel_frame(self, row: int, detect: bool):
        from PySide6.QtWidgets import QApplication, QMessageBox, QProgressDialog

        from nvr.mediaio import grab_rtsp_frame
        from nvr.streams.crop import crop_frame

        channels = self.camera.channels()
        if row < 0 or row >= len(channels):
            row = 0
        if not channels:
            QMessageBox.warning(self, "Кадр", "У камеры нет канала.")
            return None
        channel = channels[row]
        progress = QProgressDialog("Беру свежий кадр канала…", "", 0, 0, self)
        progress.setWindowTitle("Кадр")
        progress.setCancelButton(None)
        progress.setMinimumDuration(0)
        progress.show()
        frame = None
        provider = getattr(self, "frame_provider", None)
        if callable(provider):
            try:
                frame = provider()
            except Exception:
                frame = None
        if frame is None:
            url = self.camera.sub_rtsp or self.camera.main_rtsp or self.sub_rtsp.text().strip() or self.main_rtsp.text().strip()
            progress.setLabelText("Живого кадра нет, читаю RTSP…")
            frame = self._grab_rtsp_off_gui(url, progress)
        progress.close()
        if frame is None or getattr(frame, "size", 0) == 0:
            QMessageBox.warning(
                self,
                "Кадр",
                "Не удалось получить свежий кадр. Проверьте, что камера онлайн, и повторите.",
            )
            return None
        cropped = crop_frame(frame, channel.crop)
        if cropped is None or cropped.size == 0:
            QMessageBox.warning(self, "Кадр", "Кадр получен, но канал обрезать не удалось.")
            return None
        return cropped

    def _grab_rtsp_off_gui(self, url: str, progress):
        import threading

        from PySide6.QtCore import QEventLoop
        from nvr.mediaio import grab_rtsp_frame

        box: dict = {}
        loop = QEventLoop(self)

        def _work() -> None:
            try:
                box["frame"] = grab_rtsp_frame(url)
            except Exception:
                box["frame"] = None
            loop.quit()

        threading.Thread(target=_work, name="camera-frame", daemon=True).start()
        loop.exec()
        progress.setLabelText("Кадр получен")
        return box.get("frame")

    def _detect_cell(self, row: int, col: int) -> str:
        item = self.channel_detect.item(row, col)
        return item.text().strip() if item else ""

    def _draw_exclude(self) -> None:
        from nvr.ui.visit_draw import VisitDrawDialog

        row = self.channel_detect.currentRow()
        if row < 0:
            row = 0
        if self.channel_detect.rowCount() == 0:
            return
        frame = self._fresh_channel_frame(row, detect=True)
        if frame is None:
            return
        dialog = VisitDrawDialog("Зона исключения", frame=frame, mode="zone", parent=self)
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        zone = dialog.canvas.zone.clamp()
        self.channel_detect.setItem(row, 11, QTableWidgetItem(f"{zone.x:.2f},{zone.y:.2f},{zone.w:.2f},{zone.h:.2f}"))

    def _visit_cell(self, row: int, col: int) -> str:
        item = self.channel_visit.item(row, col)
        return item.text().strip() if item else ""

    def _draw_visit(self, mode: str) -> None:
        from nvr.ui.visit_draw import VisitDrawDialog

        row = self.channel_visit.currentRow()
        if row < 0:
            row = 0
        if self.channel_visit.rowCount() == 0:
            return
        frame = self._fresh_channel_frame(row, detect=False)
        if frame is None:
            return
        dialog = VisitDrawDialog("Линия прохода" if mode == "line" else "Зона прохода", frame=frame, mode=mode, parent=self)
        if dialog.exec() != dialog.DialogCode.Accepted:
            return
        if mode == "line":
            line = dialog.canvas.line()
            for col, value in enumerate((line.x1, line.y1, line.x2, line.y2), start=2):
                self.channel_visit.setItem(row, col, QTableWidgetItem(f"{value:.3f}"))
        else:
            zone = dialog.canvas.zone.clamp()
            self.channel_visit.setItem(row, 7, QTableWidgetItem(f"{zone.x:.2f},{zone.y:.2f},{zone.w:.2f},{zone.h:.2f}"))
        widget = self.channel_visit.cellWidget(row, 1)
        if isinstance(widget, QCheckBox):
            widget.setChecked(True)

    def _checked(self, row: int, col: int) -> bool:
        widget = self.channel_detect.cellWidget(row, col)
        return bool(widget.isChecked()) if isinstance(widget, QCheckBox) else True

    def _cell(self, row: int, col: int) -> str:
        item = self.channel_detect.item(row, col)
        return item.text().strip() if item else ""

    def _read_crops(self) -> list[CropRect]:
        crops: list[CropRect] = []
        for row in range(self.crops.rowCount()):
            def cell(col: int) -> str:
                item = self.crops.item(row, col)
                return item.text().strip() if item else ""

            try:
                crop = CropRect(
                    x=float(cell(1) or 0),
                    y=float(cell(2) or 0),
                    w=float(cell(3) or 1),
                    h=float(cell(4) or 1),
                    name=cell(0),
                ).clamp()
            except ValueError:
                continue
            crops.append(crop)
        return crops
