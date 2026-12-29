"""Архив: сетка воспроизведения, шкала суток, поиск и экспорт."""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

from PySide6.QtCore import QDate, QDateTime, QLocale, QTime, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QCalendarWidget,
    QCheckBox,
    QComboBox,
    QDateTimeEdit,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSlider,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from nvr.archive.export import export_interval
from nvr.archive.kinds import KIND_ALL, KIND_CONTINUOUS, KIND_LABELS, KIND_MANUAL, KIND_MOTION
from nvr.archive.player import ArchivePlayer
from nvr.archive.timeline import (
    TimelineSegment,
    days_with_recordings,
    load_day_segments,
    segments_for_channel,
)
from nvr.mediaio import write_image
from nvr.models import Camera, VirtualChannel
from nvr.paths import default_snapshot_dir
from nvr.ui.icons import set_button_icon
from nvr.ui.video_widget import VideoWidget

KIND_COLORS = {
    KIND_CONTINUOUS: QColor("#22d3ee"),
    KIND_MOTION: QColor("#d946ef"),
    KIND_MANUAL: QColor("#f0b429"),
}


def _channel_label(camera: Camera | None, channel_index: int | None) -> str:
    if channel_index is None:
        return "весь кадр" if camera and len(camera.channels()) > 1 else ""
    if camera is None:
        return f"канал {channel_index + 1}"
    for channel in camera.channels():
        if channel.index == channel_index:
            return channel.name
    return f"канал {channel_index + 1}"


def recording_list_label(camera: Camera | None, camera_name: str, channel_index: int | None) -> str:
    """Подпись записи: «IP-Camera / верх», без повторного имени камеры."""
    name = camera.name if camera is not None else camera_name
    if channel_index is None:
        if camera is not None and len(camera.channels()) > 1:
            return f"{name} / весь кадр"
        return name
    channel_name = _channel_label(camera, channel_index)
    prefix = f"{name} / "
    if channel_name == name or channel_name.startswith(prefix):
        return channel_name
    return f"{prefix}{channel_name}"


def preferred_channel_index(channel_indexes: list[int | None]) -> int | None:
    """Канал, который стоит выбрать, если записей всего кадра нет."""
    indexes = sorted({index for index in channel_indexes if index is not None})
    if not indexes:
        return None
    return indexes[0]


class RecordingCalendar(QCalendarWidget):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.recorded_days: set[str] = set()
        self.setLocale(QLocale(QLocale.Language.Russian, QLocale.Country.Russia))
        self.setGridVisible(False)
        self.setVerticalHeaderFormat(QCalendarWidget.VerticalHeaderFormat.NoVerticalHeader)
        self.setNavigationBarVisible(True)

    def set_recorded_days(self, days: set[str]) -> None:
        self.recorded_days = set(days)
        self.updateCells()

    def paintCell(self, painter, rect, date) -> None:  # noqa: N802
        super().paintCell(painter, rect, date)
        if date.toString("yyyy-MM-dd") not in self.recorded_days:
            return
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#3ddc84"))
        painter.drawEllipse(rect.center().x() - 2, rect.bottom() - 6, 4, 4)
        painter.restore()


class TimelineWidget(QWidget):
    seekRequested = Signal(object)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.rows: list[tuple[str, list[TimelineSegment]]] = []
        self.day = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
        self.playhead = self.day
        self.view_start = 0.0
        self.view_hours = 24.0
        self._drag_x: int | None = None
        self.setMinimumHeight(150)
        self.setMouseTracking(True)

    def set_rows(self, day: datetime, rows: list[tuple[str, list[TimelineSegment]]]) -> None:
        self.day = day.replace(hour=0, minute=0, second=0, microsecond=0)
        self.rows = rows
        self.update()

    def set_playhead(self, moment: datetime) -> None:
        self.playhead = moment
        self.update()

    def set_zoom(self, hours: float) -> None:
        self.view_hours = min(24.0, max(0.25, hours))
        self._clamp_view()
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#10141b"))
        left = 132
        right = self.width() - 12
        width = max(1, right - left)
        painter.setPen(QColor("#8ea4bb"))
        step = 2 if self.view_hours > 6 else 1 if self.view_hours > 2 else 0.25
        hour = self.view_start
        while hour <= self.view_start + self.view_hours + 0.001:
            x = left + int(width * (hour - self.view_start) / self.view_hours)
            painter.setPen(QColor("#243244"))
            painter.drawLine(x, 22, x, self.height() - 8)
            painter.setPen(QColor("#c5d4e4"))
            total_min = int(round(hour * 60))
            label = f"{total_min // 60:02d}:{total_min % 60:02d}"
            painter.drawText(x - 16, 16, label)
            hour += step
        row_h = 26
        for index, (name, segments) in enumerate(self.rows):
            y = 28 + index * row_h
            painter.setPen(QColor("#e7eef7"))
            painter.drawText(10, y + 16, name)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#3ddc84"))
            painter.drawEllipse(118, y + 8, 8, 8)
            painter.setBrush(QColor("#1a2330"))
            painter.drawRoundedRect(left, y + 7, width, 10, 4, 4)
            for segment in segments:
                start_h = self._hours(segment.started_at)
                end_h = self._hours(segment.ended_at)
                if end_h < self.view_start or start_h > self.view_start + self.view_hours:
                    continue
                x1 = left + int(width * (max(start_h, self.view_start) - self.view_start) / self.view_hours)
                x2 = left + int(width * (min(end_h, self.view_start + self.view_hours) - self.view_start) / self.view_hours)
                painter.setBrush(KIND_COLORS.get(segment.kind, KIND_COLORS[KIND_CONTINUOUS]))
                painter.drawRoundedRect(x1, y + 7, max(3, x2 - x1), 10, 4, 4)
        play_h = self._hours(self.playhead)
        if self.view_start <= play_h <= self.view_start + self.view_hours:
            x = left + int(width * (play_h - self.view_start) / self.view_hours)
            painter.setPen(QPen(QColor("#ff4d5e"), 2))
            painter.drawLine(x, 20, x, self.height() - 6)
            bubble = self.playhead.strftime("%H:%M:%S")
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#ff4d5e"))
            painter.drawRoundedRect(x - 28, 2, 56, 16, 4, 4)
            painter.setPen(QColor("#ffffff"))
            painter.drawText(x - 24, 14, bubble)

    def wheelEvent(self, event) -> None:  # noqa: N802
        delta = event.angleDelta().y()
        factor = 0.8 if delta > 0 else 1.25
        anchor = self._hour_at(event.position().x())
        self.view_hours = min(24.0, max(0.25, self.view_hours * factor))
        self.view_start = anchor - (anchor - self.view_start) * factor
        self._clamp_view()
        self.update()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_x = int(event.position().x())
            self._seek_at(self._drag_x)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._drag_x is None:
            return
        x = int(event.position().x())
        if abs(x - self._drag_x) > 6 and not (event.buttons() & Qt.MouseButton.LeftButton):
            return
        if event.modifiers() & Qt.KeyboardModifier.ShiftModifier or abs(x - self._drag_x) > 18:
            hours = (self._drag_x - x) / max(1, self.width() - 144) * self.view_hours
            self.view_start += hours
            self._clamp_view()
            self._drag_x = x
            self.update()
            return
        self._seek_at(x)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        self._drag_x = None

    def _seek_at(self, x: int) -> None:
        hour = self._hour_at(x)
        moment = self.day + timedelta(hours=hour)
        self.playhead = moment
        self.seekRequested.emit(moment)
        self.update()

    def _hour_at(self, x: float) -> float:
        left = 132
        width = max(1, self.width() - 12 - left)
        ratio = min(1.0, max(0.0, (x - left) / width))
        return self.view_start + ratio * self.view_hours

    def _hours(self, moment: datetime) -> float:
        return (moment - self.day).total_seconds() / 3600.0

    def _clamp_view(self) -> None:
        self.view_start = min(max(0.0, self.view_start), max(0.0, 24.0 - self.view_hours))


class PlaybackWidget(QWidget):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.storage = Path.home()
        self.cameras: list[Camera] = []
        self.snapshot_dir = default_snapshot_dir()
        self.layout_size = 4
        self.selected_index = 0
        self.playing = False
        self.speed = 1.0
        self.sync = True
        self.enlarged = False
        self.playhead = datetime.now()
        self.cells: list[dict] = []
        self.players: list[ArchivePlayer] = []
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._build()

    def _build(self) -> None:
        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        center = QVBoxLayout()
        center.setContentsMargins(8, 8, 8, 6)
        self.grid_host = QWidget()
        self.grid = QGridLayout(self.grid_host)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(6)
        center.addWidget(self.grid_host, 1)

        transport = QHBoxLayout()
        self.speed_box = QComboBox()
        for label, value in (("½×", 0.5), ("1×", 1.0), ("2×", 2.0), ("4×", 4.0), ("8×", 8.0)):
            self.speed_box.addItem(label, value)
        self.speed_box.setCurrentIndex(1)
        self.speed_box.currentIndexChanged.connect(self._speed_changed)
        transport.addWidget(self.speed_box)
        self.btn_snapshot = self._icon_button("camera-shot", "Снимок")
        self.btn_export = self._icon_button("export", "Экспорт")
        self.btn_prev = self._icon_button("prev", "Кадр назад")
        self.btn_back = self._icon_button("rewind", "Назад")
        self.btn_play = QPushButton()
        self.btn_play.setObjectName("PlayButton")
        self.btn_play.setToolTip("Пуск")
        set_button_icon(self.btn_play, "play", "#22d3ee", 20)
        self.btn_forward = self._icon_button("forward", "Вперёд")
        self.btn_next = self._icon_button("next", "Кадр вперёд")
        self.btn_full = self._icon_button("fullscreen", "На весь экран")
        self.btn_stop = self._icon_button("stop", "Стоп")
        for btn in (
            self.btn_snapshot,
            self.btn_export,
            self.btn_prev,
            self.btn_back,
        ):
            transport.addWidget(btn)
        transport.addWidget(self.btn_play)
        for btn in (self.btn_forward, self.btn_next, self.btn_full, self.btn_stop):
            transport.addWidget(btn)
        self.sync_box = QCheckBox("Синхронно")
        self.sync_box.setChecked(True)
        self.sync_box.toggled.connect(self._sync_changed)
        transport.addWidget(self.sync_box)
        transport.addStretch(1)
        self.grid_box = QComboBox()
        for size in (1, 4, 9, 16):
            self.grid_box.addItem(f"Сетка {size}", size)
        self.grid_box.setCurrentIndex(1)
        self.grid_box.currentIndexChanged.connect(self._layout_changed)
        transport.addWidget(self.grid_box)
        center.addLayout(transport)

        self.timeline = TimelineWidget()
        self.timeline.seekRequested.connect(self.seek)
        center.addWidget(self.timeline)
        zoom_row = QHBoxLayout()
        zoom_row.addWidget(QLabel("Масштаб"))
        self.zoom = QSlider(Qt.Orientation.Horizontal)
        self.zoom.setRange(1, 100)
        self.zoom.setValue(1)
        self.zoom.valueChanged.connect(self._zoom_changed)
        zoom_row.addWidget(self.zoom, 1)
        legend = QLabel("постоянная   движение   ручная")
        legend.setStyleSheet("color: #c5d4e4;")
        zoom_row.addWidget(legend)
        center.addLayout(zoom_row)
        root.addLayout(center, 1)

        side = QWidget()
        side.setObjectName("ArchiveSide")
        side.setFixedWidth(300)
        side_layout = QVBoxLayout(side)
        side_layout.setContentsMargins(10, 10, 10, 10)
        title = QLabel("Камеры и каналы")
        title.setObjectName("PanelTitle")
        side_layout.addWidget(title)
        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.itemChanged.connect(self._tree_changed)
        side_layout.addWidget(self.tree, 1)
        side_layout.addWidget(QLabel("Тип записи"))
        self.kind_box = QComboBox()
        for key in (KIND_ALL, KIND_CONTINUOUS, KIND_MOTION, KIND_MANUAL):
            self.kind_box.addItem(KIND_LABELS[key], key)
        side_layout.addWidget(self.kind_box)
        side_layout.addWidget(QLabel("Начало"))
        self.start_edit = QDateTimeEdit()
        side_layout.addWidget(self.start_edit)
        side_layout.addWidget(QLabel("Конец"))
        self.end_edit = QDateTimeEdit()
        side_layout.addWidget(self.end_edit)
        for edit in (self.start_edit, self.end_edit):
            edit.setDisplayFormat("dd.MM.yyyy HH:mm:ss")
            edit.setCalendarPopup(True)
        self.btn_search = QPushButton("Найти записи")
        self.btn_search.setObjectName("PrimaryButton")
        self.btn_search.clicked.connect(self.search)
        side_layout.addWidget(self.btn_search)
        self.calendar = RecordingCalendar()
        self.calendar.setFixedHeight(210)
        self.calendar.clicked.connect(self._calendar_picked)
        side_layout.addWidget(self.calendar)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setWidget(side)
        scroll.setFixedWidth(312)
        root.addWidget(scroll)

        self.btn_play.clicked.connect(self.toggle_play)
        self.btn_stop.clicked.connect(self.stop)
        self.btn_prev.clicked.connect(lambda: self.step(-1))
        self.btn_next.clicked.connect(lambda: self.step(1))
        self.btn_back.clicked.connect(lambda: self.seek(self.playhead - timedelta(seconds=10)))
        self.btn_forward.clicked.connect(lambda: self.seek(self.playhead + timedelta(seconds=10)))
        self.btn_snapshot.clicked.connect(self.take_snapshot)
        self.btn_export.clicked.connect(self.export_selected)
        self.btn_full.clicked.connect(self.toggle_enlarge)
        self._rebuild_grid()

    def _icon_button(self, name: str, tip: str) -> QPushButton:
        btn = QPushButton()
        btn.setObjectName("TransportButton")
        btn.setToolTip(tip)
        set_button_icon(btn, name, "#d7faff", 16)
        return btn

    def set_context(self, cameras: list[Camera], storage: str) -> None:
        self.cameras = cameras
        self.storage = Path(storage)
        self._fill_tree()
        days = days_with_recordings(self.storage)
        self.calendar.set_recorded_days(days)
        day = datetime.now()
        if days:
            latest = max(days)
            day = datetime.strptime(latest, "%Y-%m-%d")
        self.calendar.setSelectedDate(QDate(day.year, day.month, day.day))
        self.start_edit.setDateTime(QDateTime(QDate(day.year, day.month, day.day), QTime(0, 0, 0)))
        self.end_edit.setDateTime(QDateTime(QDate(day.year, day.month, day.day), QTime(23, 59, 59)))
        self.search()

    def search(self) -> None:
        start = self.start_edit.dateTime().toPython()
        end = self.end_edit.dateTime().toPython()
        kind = self.kind_box.currentData() or KIND_ALL
        day = datetime(start.year, start.month, start.day)
        loaded = load_day_segments(
            self.storage,
            day,
            kind=kind,
            range_start=start,
            range_end=end,
        )
        checked = self._checked_channels()
        self.cells = []
        self.players = []
        for camera, channel in checked[: self.layout_size]:
            split = len(camera.channels()) > 1
            segments = segments_for_channel(loaded, camera.id, channel.index, split=split)
            player = ArchivePlayer()
            crop = channel.crop if split else None
            player.set_segments(segments, crop)
            self.cells.append({"camera": camera, "channel": channel, "segments": segments, "player": player})
            self.players.append(player)
        self._rebuild_grid()
        rows = [(cell["channel"].name, cell["segments"]) for cell in self.cells]
        self.timeline.set_rows(day, rows)
        first = None
        for cell in self.cells:
            if cell["segments"]:
                first = cell["segments"][0].started_at
                break
        self.seek(first or start)
        self.calendar.set_recorded_days(days_with_recordings(self.storage))

    def seek(self, moment: datetime) -> None:
        self.playhead = moment
        targets = self.cells if self.sync else self.cells[self.selected_index : self.selected_index + 1]
        for cell in targets:
            player: ArchivePlayer = cell["player"]
            if player.seek(moment):
                frame = player.read()
                tile = cell.get("tile")
                if tile is not None and frame is not None:
                    tile.set_frame(frame)
                    tile.timestamp = player.position.strftime("%d.%m.%Y %H:%M:%S")
        self.timeline.set_playhead(self.playhead)

    def toggle_play(self) -> None:
        self.playing = not self.playing
        set_button_icon(self.btn_play, "pause" if self.playing else "play", "#22d3ee", 20)
        if self.playing:
            self._timer.start(self._interval_ms())
        else:
            self._timer.stop()

    def stop(self) -> None:
        self.playing = False
        self._timer.stop()
        set_button_icon(self.btn_play, "play", "#22d3ee", 20)
        for player in self.players:
            player.close()

    def step(self, direction: int) -> None:
        self.playing = False
        self._timer.stop()
        targets = self.cells if self.sync else self.cells[self.selected_index : self.selected_index + 1]
        for cell in targets:
            frame = cell["player"].step(direction)
            tile = cell.get("tile")
            if tile is not None and frame is not None:
                tile.set_frame(frame)
            self.playhead = cell["player"].position
        self.timeline.set_playhead(self.playhead)

    def take_snapshot(self) -> None:
        if not self.cells:
            return
        cell = self.cells[min(self.selected_index, len(self.cells) - 1)]
        frame = cell["player"].last_frame
        if frame is None:
            QMessageBox.warning(self, "Снимок", "Нет кадра для снимка.")
            return
        folder = Path(self.snapshot_dir)
        folder.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        path = folder / f"архив_{stamp}.jpg"
        write_image(path, frame)

    def export_selected(self) -> None:
        if not self.cells:
            return
        cell = self.cells[min(self.selected_index, len(self.cells) - 1)]
        start = self.start_edit.dateTime().toPython()
        end = self.end_edit.dateTime().toPython()
        dest, _ = QFileDialog.getSaveFileName(self, "Экспорт", "архив.mkv", "Видео (*.mkv *.mp4)")
        if not dest:
            return
        try:
            export_interval(cell["segments"], start, end, Path(dest))
        except Exception as exc:
            QMessageBox.warning(self, "Экспорт", str(exc))

    def toggle_enlarge(self) -> None:
        self.enlarged = not self.enlarged
        self._rebuild_grid()

    def _tick(self) -> None:
        if not self.playing:
            return
        steps = max(1, int(self.speed)) if self.speed >= 1 else 1
        targets = self.cells if self.sync else self.cells[self.selected_index : self.selected_index + 1]
        for cell in targets:
            frame = None
            for _ in range(steps):
                frame = cell["player"].read()
            tile = cell.get("tile")
            if tile is not None and frame is not None:
                tile.set_frame(frame)
                tile.timestamp = cell["player"].position.strftime("%d.%m.%Y %H:%M:%S")
            if self.sync or cell is targets[0]:
                self.playhead = cell["player"].position
        self.timeline.set_playhead(self.playhead)

    def _interval_ms(self) -> int:
        fps = 15.0
        if self.players:
            fps = self.players[0].fps or 15.0
        rate = fps * (self.speed if self.speed < 1 else 1.0)
        return max(15, int(1000 / max(rate, 1.0)))

    def _rebuild_grid(self) -> None:
        while self.grid.count():
            item = self.grid.takeAt(0)
            widget = item.widget()
            if widget:
                widget.setParent(None)
        visible = self.cells
        if self.enlarged and self.cells:
            visible = [self.cells[min(self.selected_index, len(self.cells) - 1)]]
            cols = 1
            count = 1
        else:
            cols = {1: 1, 4: 2, 9: 3, 16: 4}[self.layout_size]
            count = self.layout_size
        for index in range(count):
            row, col = divmod(index, cols)
            if index < len(visible):
                cell = visible[index]
                tile = VideoWidget(cell["channel"].key)
                tile.title = cell["channel"].name
                tile.show_timestamp = True
                tile.selected = self.cells.index(cell) == self.selected_index
                tile.clicked.connect(self._select_cell)
                frame = cell["player"].last_frame
                if frame is not None:
                    tile.set_frame(frame)
                cell["tile"] = tile
                self.grid.addWidget(tile, row, col)
            else:
                empty = VideoWidget("")
                empty.status = "Пусто"
                self.grid.addWidget(empty, row, col)
        for i in range(4):
            self.grid.setColumnStretch(i, 1 if i < cols else 0)
            self.grid.setRowStretch(i, 1)

    def _select_cell(self, key: str) -> None:
        for index, cell in enumerate(self.cells):
            if cell["channel"].key == key:
                self.selected_index = index
                break
        for index, cell in enumerate(self.cells):
            tile = cell.get("tile")
            if tile is not None:
                tile.selected = index == self.selected_index
                tile.update()

    def _fill_tree(self) -> None:
        self.tree.blockSignals(True)
        self.tree.clear()
        for camera in self.cameras:
            parent = QTreeWidgetItem([camera.name])
            parent.setFlags(parent.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            parent.setCheckState(0, Qt.CheckState.Checked)
            parent.setData(0, Qt.ItemDataRole.UserRole, camera.id)
            self.tree.addTopLevelItem(parent)
            parent.setExpanded(True)
            for channel in camera.channels():
                child = QTreeWidgetItem([channel.name])
                child.setFlags(child.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                child.setCheckState(0, Qt.CheckState.Checked)
                child.setData(0, Qt.ItemDataRole.UserRole, channel.key)
                parent.addChild(child)
        self.tree.blockSignals(False)

    def _checked_channels(self) -> list[tuple[Camera, VirtualChannel]]:
        checked: list[tuple[Camera, VirtualChannel]] = []
        cameras = {camera.id: camera for camera in self.cameras}
        for i in range(self.tree.topLevelItemCount()):
            parent = self.tree.topLevelItem(i)
            camera = cameras.get(parent.data(0, Qt.ItemDataRole.UserRole))
            if camera is None:
                continue
            for j in range(parent.childCount()):
                child = parent.child(j)
                if child.checkState(0) != Qt.CheckState.Checked:
                    continue
                key = child.data(0, Qt.ItemDataRole.UserRole)
                for channel in camera.channels():
                    if channel.key == key:
                        checked.append((camera, channel))
        return checked

    def _tree_changed(self, item, _column) -> None:
        if item.childCount():
            state = item.checkState(0)
            self.tree.blockSignals(True)
            for i in range(item.childCount()):
                item.child(i).setCheckState(0, state)
            self.tree.blockSignals(False)

    def _calendar_picked(self, date: QDate) -> None:
        self.start_edit.setDateTime(QDateTime(date, QTime(0, 0, 0)))
        self.end_edit.setDateTime(QDateTime(date, QTime(23, 59, 59)))
        self.search()

    def _layout_changed(self) -> None:
        self.layout_size = int(self.grid_box.currentData() or 4)
        self.enlarged = False
        self.search()

    def _speed_changed(self) -> None:
        self.speed = float(self.speed_box.currentData() or 1.0)
        if self.playing:
            self._timer.start(self._interval_ms())

    def _sync_changed(self, checked: bool) -> None:
        self.sync = bool(checked)

    def _zoom_changed(self, value: int) -> None:
        hours = 24.0 * (1.0 - (value - 1) / 110.0)
        self.timeline.set_zoom(hours)
