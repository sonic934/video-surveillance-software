"""Архив: сетка воспроизведения, шкала суток, поиск и экспорт."""

from __future__ import annotations

import logging
import threading
from datetime import datetime, timedelta
from pathlib import Path

from PySide6.QtCore import QDate, QDateTime, QTime, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDateTimeEdit,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QSlider,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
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
from nvr.events import EVENT_LABELS, event_moment, filter_events, load_events
from nvr.mediaio import write_image
from nvr.models import Camera, VirtualChannel
from nvr.paths import default_snapshot_dir
from nvr.ui.icons import set_button_icon
from nvr.ui.video_widget import VideoWidget

log = logging.getLogger(__name__)

KIND_COLORS = {
    KIND_CONTINUOUS: QColor("#22d3ee"),
    KIND_MOTION: QColor("#d946ef"),
    KIND_MANUAL: QColor("#f0b429"),
}
ROW_COLORS = ("#22d3ee", "#d946ef", "#f59e0b", "#34d399", "#60a5fa", "#fb7185", "#a78bfa", "#f97316")
CHECK_COLORS = ("#3b82f6", "#22c55e", "#f59e0b", "#38bdf8", "#a855f7", "#f43f5e")
CHECK_ROLE = Qt.ItemDataRole.UserRole + 1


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


def _status_icon(online: bool) -> QIcon:
    pix = QPixmap(12, 12)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor("#3ddc84") if online else QColor("#ff5a67"))
    painter.drawEllipse(1, 1, 10, 10)
    painter.end()
    return QIcon(pix)


def preferred_channel_index(channel_indexes: list[int | None]) -> int | None:
    """Канал, который стоит выбрать, если записей всего кадра нет."""
    indexes = sorted({index for index in channel_indexes if index is not None})
    if not indexes:
        return None
    return indexes[0]


MONTHS_RU = (
    "",
    "Январь",
    "Февраль",
    "Март",
    "Апрель",
    "Май",
    "Июнь",
    "Июль",
    "Август",
    "Сентябрь",
    "Октябрь",
    "Ноябрь",
    "Декабрь",
)
WEEKDAYS_RU = ("Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс")


class LegendWidget(QWidget):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.items: list[tuple[str, str]] = [
            ("#22d3ee", "постоянная"),
            ("#d946ef", "движение"),
            ("#f0b429", "ручная"),
        ]
        self.setMinimumWidth(220)
        self.setFixedHeight(22)

    def set_items(self, items: list[tuple[str, str]]) -> None:
        self.items = items or self.items
        width = 8
        metrics = self.fontMetrics()
        for _color, label in self.items:
            width += 22 + metrics.horizontalAdvance(label) + 12
        self.setMinimumWidth(max(120, width))
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        x = 0
        for color, label in self.items:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(color))
            painter.drawRoundedRect(x, 7, 18, 8, 4, 4)
            painter.setPen(QColor("#d5e2ef"))
            painter.drawText(x + 24, 16, label)
            x += 24 + painter.fontMetrics().horizontalAdvance(label) + 12


class ColorCheckDelegate(QStyledItemDelegate):
    def paint(self, painter, option, index) -> None:  # noqa: N802
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        # Сначала обычная отрисовка, чтобы текст остался справа от чекбокса.
        super().paint(painter, option, index)
        widget = opt.widget
        style = widget.style() if widget is not None else None
        if index.column() != 0 or style is None:
            return
        if not (opt.features & QStyleOptionViewItem.ViewItemFeature.HasCheckIndicator):
            return
        rect = style.subElementRect(QStyle.SubElement.SE_ItemViewItemCheckIndicator, opt, widget)
        color = QColor(str(index.data(CHECK_ROLE) or "#3b82f6"))
        state = index.data(Qt.ItemDataRole.CheckStateRole)
        checked = state == Qt.CheckState.Checked or state == Qt.CheckState.Checked.value
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(QPen(color, 1))
        painter.setBrush(color if checked else QColor("#0b1220"))
        painter.drawRoundedRect(rect.adjusted(0, 0, -1, -1), 3, 3)
        if checked:
            painter.setPen(QPen(QColor("#ffffff"), 2))
            painter.drawLine(rect.left() + 3, rect.center().y(), rect.left() + 6, rect.bottom() - 4)
            painter.drawLine(rect.left() + 6, rect.bottom() - 4, rect.right() - 3, rect.top() + 3)
        painter.restore()


class RecordingCalendar(QWidget):
    clicked = Signal(object)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.recorded_days: set[str] = set()
        today = QDate.currentDate()
        self.year = today.year()
        self.month = today.month()
        self.selected = today
        self.setMinimumHeight(210)
        self.setFixedHeight(216)

    def set_recorded_days(self, days: set[str]) -> None:
        self.recorded_days = set(days)
        self.update()

    def setSelectedDate(self, date: QDate) -> None:
        self.selected = date
        self.year = date.year()
        self.month = date.month()
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#121821"))
        painter.setPen(QColor("#e7eef7"))
        title = f"{MONTHS_RU[self.month]} {self.year}"
        painter.drawText(self.rect().adjusted(0, 4, 0, 0), Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop, title)
        painter.setPen(QColor("#22d3ee"))
        painter.drawText(8, 18, "‹")
        painter.drawText(self.width() - 16, 18, "›")
        cell_w = self.width() / 7
        painter.setPen(QColor("#9eb4c9"))
        for index, name in enumerate(WEEKDAYS_RU):
            painter.drawText(int(index * cell_w), 28, int(cell_w), 18, Qt.AlignmentFlag.AlignCenter, name)
        first = QDate(self.year, self.month, 1)
        start = first.addDays(-(first.dayOfWeek() - 1))
        for index in range(42):
            date = start.addDays(index)
            row, col = divmod(index, 7)
            rect_x = int(col * cell_w)
            rect_y = 46 + row * 26
            today = QDate.currentDate()
            if date == self.selected:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor("#2563eb"))
                painter.drawRoundedRect(rect_x + 4, rect_y, int(cell_w) - 8, 20, 6, 6)
            elif date == today:
                painter.setPen(QPen(QColor("#38bdf8"), 1))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRoundedRect(rect_x + 4, rect_y, int(cell_w) - 8, 20, 6, 6)
            painter.setPen(QColor("#e7eef7") if date.month() == self.month else QColor("#5c6b7c"))
            painter.drawText(rect_x, rect_y, int(cell_w), 16, Qt.AlignmentFlag.AlignCenter, str(date.day()))
            day_key = f"{date.year():04d}-{date.month():02d}-{date.day():02d}"
            if day_key in self.recorded_days:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor("#3ddc84"))
                painter.drawEllipse(rect_x + int(cell_w / 2) - 3, rect_y + 15, 6, 6)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.position().y() < 24:
            if event.position().x() < 24:
                self._shift(-1)
            elif event.position().x() > self.width() - 24:
                self._shift(1)
            return
        cell_w = self.width() / 7
        col = int(event.position().x() / cell_w)
        row = int((event.position().y() - 46) / 26)
        if row < 0 or row > 5 or col < 0 or col > 6:
            return
        first = QDate(self.year, self.month, 1)
        start = first.addDays(-(first.dayOfWeek() - 1))
        date = start.addDays(row * 7 + col)
        self.selected = date
        self.year = date.year()
        self.month = date.month()
        self.clicked.emit(date)
        self.update()

    def _shift(self, delta: int) -> None:
        month = self.month + delta
        year = self.year
        if month < 1:
            month = 12
            year -= 1
        elif month > 12:
            month = 1
            year += 1
        self.month = month
        self.year = year
        self.update()


EVENT_MARK_COLORS = {
    "motion": QColor("#f59e0b"),
    "person": QColor("#22c55e"),
    "vehicle": QColor("#38bdf8"),
}


class TimelineWidget(QWidget):
    seekRequested = Signal(object)
    scrubRequested = Signal(object)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.rows: list[tuple[str, list[TimelineSegment], str]] = []
        self.row_keys: list[str] = []
        self.events: list = []
        self.day = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
        self.playhead = self.day
        self.view_start = 0.0
        self.view_hours = 24.0
        self._drag_x: int | None = None
        self.setMinimumHeight(150)
        self.setMouseTracking(True)

    def set_rows(self, day: datetime, rows: list[tuple[str, list[TimelineSegment], str]], keys: list[str] | None = None) -> None:
        self.day = day.replace(hour=0, minute=0, second=0, microsecond=0)
        self.rows = rows
        self.row_keys = list(keys or [])
        self.update()

    def set_events(self, events: list) -> None:
        self.events = list(events)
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
        painter.fillRect(self.rect(), QColor("#121821"))
        left = 132
        right = self.width() - 12
        width = max(1, right - left)
        painter.setPen(QColor("#8ea4bb"))
        label_w = painter.fontMetrics().horizontalAdvance("00:00") + 18
        max_labels = max(2, width // max(1, label_w))
        raw_step = self.view_hours / max(1, max_labels - 1)
        step = 2.0
        for candidate in (0.25, 0.5, 1.0, 2.0, 3.0, 4.0, 6.0):
            if candidate + 1e-6 >= raw_step:
                step = candidate
                break
        hour = self.view_start
        ticks: list[tuple[int, str]] = []
        while hour <= self.view_start + self.view_hours + 0.001:
            x = left + int(width * (hour - self.view_start) / self.view_hours)
            painter.setPen(QColor("#243244"))
            painter.drawLine(x, 22, x, self.height() - 8)
            total_min = int(round(hour * 60))
            ticks.append((x, f"{total_min // 60:02d}:{total_min % 60:02d}"))
            hour += step
        end_hour = self.view_start + self.view_hours
        if not ticks or abs((self.view_start + step * (len(ticks) - 1)) - end_hour) > 0.001:
            end_x = left + width
            end_min = int(round(end_hour * 60))
            ticks.append((end_x, f"{end_min // 60:02d}:{end_min % 60:02d}"))
            painter.setPen(QColor("#243244"))
            painter.drawLine(end_x, 22, end_x, self.height() - 8)
        painter.setPen(QColor("#c5d4e4"))
        last_right = -100
        play_h = self._hours(self.playhead)
        play_x = None
        if self.view_start <= play_h <= self.view_start + self.view_hours:
            play_x = left + int(width * (play_h - self.view_start) / self.view_hours)
        for x, label in ticks:
            if play_x is not None and abs(x - play_x) < 42:
                continue
            text_w = painter.fontMetrics().horizontalAdvance(label)
            text_x = min(max(4, x - text_w // 2), max(4, self.width() - text_w - 4))
            if text_x < last_right + 10:
                continue
            painter.drawText(text_x, 16, label)
            last_right = text_x + text_w
        row_h = 28
        for index, (name, segments, row_color) in enumerate(self.rows):
            y = 28 + index * row_h
            painter.setPen(QColor("#e7eef7"))
            painter.drawText(10, y + 18, name)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#3ddc84"))
            painter.drawEllipse(118, y + 9, 8, 8)
            painter.setBrush(QColor("#1a2330"))
            painter.drawRoundedRect(left, y + 6, width, 16, 8, 8)
            for segment in segments:
                start_h = self._hours(segment.started_at)
                end_h = self._hours(segment.ended_at)
                if end_h < self.view_start or start_h > self.view_start + self.view_hours:
                    continue
                x1 = left + int(width * (max(start_h, self.view_start) - self.view_start) / self.view_hours)
                x2 = left + int(width * (min(end_h, self.view_start + self.view_hours) - self.view_start) / self.view_hours)
                color = QColor(row_color or KIND_COLORS.get(segment.kind, KIND_COLORS[KIND_CONTINUOUS]).name())
                glow = QColor(color)
                glow.setAlpha(90)
                painter.setBrush(glow)
                painter.drawRoundedRect(x1 - 2, y + 4, max(10, x2 - x1 + 4), 20, 9, 9)
                painter.setBrush(color)
                painter.drawRoundedRect(x1, y + 6, max(6, x2 - x1), 16, 8, 8)
            row_key = self.row_keys[index] if index < len(self.row_keys) else ""
            for item in self.events:
                if row_key and getattr(item, "channel_key", "") != row_key:
                    continue
                moment = event_moment(item)
                if moment is None or moment.date() != self.day.date():
                    continue
                mark_h = self._hours(moment)
                if mark_h < self.view_start or mark_h > self.view_start + self.view_hours:
                    continue
                mx = left + int(width * (mark_h - self.view_start) / self.view_hours)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(EVENT_MARK_COLORS.get(getattr(item, "kind", ""), QColor("#f8fafc")))
                painter.drawEllipse(mx - 3, y + 2, 6, 6)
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
            self._preview_at(self._drag_x)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._drag_x is None:
            return
        x = int(event.position().x())
        if abs(x - self._drag_x) > 6 and not (event.buttons() & Qt.MouseButton.LeftButton):
            return
        if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            hours = (self._drag_x - x) / max(1, self.width() - 144) * self.view_hours
            self.view_start += hours
            self._clamp_view()
            self._drag_x = x
            self.update()
            return
        self._drag_x = x
        self._preview_at(x)
        self.scrubRequested.emit(self.playhead)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if self._drag_x is not None and event.button() == Qt.MouseButton.LeftButton:
            self._seek_at(int(event.position().x()))
        self._drag_x = None

    def _preview_at(self, x: int) -> None:
        hour = self._hour_at(x)
        self.playhead = self.day + timedelta(hours=hour)
        self.update()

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
    searchReady = Signal(int, object)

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
        self._hold_playhead = False
        self.cells: list[dict] = []
        self.players: list[ArchivePlayer] = []
        self._recording_keys: set[str] = set()
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._search_gen = 0
        self._close_thread: threading.Thread | None = None
        self.searchReady.connect(self._apply_search)
        self._build()

    def _build(self) -> None:
        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        center = QVBoxLayout()
        center.setContentsMargins(8, 8, 8, 8)
        center.setSpacing(8)
        self.grid_host = QWidget()
        self.grid = QGridLayout(self.grid_host)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(6)
        center.addWidget(self.grid_host, 1)

        transport_bar = QWidget()
        transport_bar.setObjectName("TransportBar")
        transport = QHBoxLayout(transport_bar)
        transport.setContentsMargins(6, 6, 6, 6)
        transport.setSpacing(4)
        self.speed_box = QComboBox()
        for label, value in (("0.5x", 0.5), ("1x", 1.0), ("2x", 2.0), ("4x", 4.0), ("8x", 8.0), ("16x", 16.0)):
            self.speed_box.addItem(label, value)
        self.speed_box.setCurrentIndex(1)
        self.speed_box.setFixedWidth(68)
        self.speed_box.currentIndexChanged.connect(self._speed_changed)
        self.btn_snapshot = self._icon_button("camera-shot", "Снимок")
        self.btn_export = self._icon_button("export", "Экспорт")
        self.btn_prev = self._icon_button("prev", "Кадр назад")
        self.btn_back = self._icon_button("rewind", "Назад")
        self.btn_play = QPushButton()
        self.btn_play.setObjectName("PlayButton")
        self.btn_play.setToolTip("Пуск")
        self.btn_play.setFixedSize(48, 48)
        set_button_icon(self.btn_play, "play", "#38bdf8", 26)
        self.btn_forward = self._icon_button("forward", "Вперёд")
        self.btn_next = self._icon_button("next", "Кадр вперёд")
        self.btn_full = self._icon_button("fullscreen", "На весь экран")
        self.btn_stop = self._icon_button("stop", "Стоп")
        transport.addWidget(self.speed_box)
        transport.addWidget(self.btn_snapshot)
        transport.addWidget(self.btn_export)
        transport.addStretch(1)
        for btn in (self.btn_prev, self.btn_back):
            transport.addWidget(btn)
        transport.addWidget(self.btn_play)
        for btn in (self.btn_forward, self.btn_next, self.btn_full, self.btn_stop):
            transport.addWidget(btn)
        transport.addStretch(1)
        self.sync_box = QCheckBox("Синхронно")
        self.sync_box.setChecked(True)
        self.sync_box.setMinimumWidth(124)
        self.sync_box.toggled.connect(self._sync_changed)
        transport.addWidget(self.sync_box)
        self.grid_box = QComboBox()
        for size in (1, 4, 9, 16):
            self.grid_box.addItem(f"Сетка {size}", size)
        self.grid_box.setCurrentIndex(1)
        self.grid_box.setMinimumWidth(100)
        self.grid_box.currentIndexChanged.connect(self._layout_changed)
        transport.addWidget(self.grid_box)
        self.btn_mute = QPushButton("Звук")
        self.btn_mute.setCheckable(True)
        self.btn_mute.setChecked(True)
        self.btn_mute.toggled.connect(self._toggle_archive_sound)
        self.volume = QSlider(Qt.Orientation.Horizontal)
        self.volume.setRange(0, 100)
        self.volume.setValue(80)
        self.volume.setFixedWidth(90)
        self.volume.valueChanged.connect(self._set_archive_volume)
        transport.addWidget(self.btn_mute)
        transport.addWidget(self.volume)
        center.addWidget(transport_bar)
        self._archive_audio = None

        timeline_panel = QWidget()
        timeline_panel.setObjectName("TimelinePanel")
        timeline_layout = QVBoxLayout(timeline_panel)
        timeline_layout.setContentsMargins(8, 6, 8, 6)
        timeline_layout.setSpacing(4)
        self.timeline = TimelineWidget()
        self.timeline.seekRequested.connect(self.seek)
        self.timeline.scrubRequested.connect(self._scrub)
        self._scrub_timer = QTimer(self)
        self._scrub_timer.setSingleShot(True)
        self._scrub_timer.timeout.connect(self._flush_scrub)
        self._scrub_moment: datetime | None = None
        timeline_layout.addWidget(self.timeline)
        zoom_row = QHBoxLayout()
        zoom_row.setSpacing(10)
        self.sync_box_bottom = QCheckBox("Синхронно")
        self.sync_box_bottom.setChecked(True)
        self.sync_box_bottom.toggled.connect(self._sync_changed)
        zoom_row.addWidget(self.sync_box_bottom)
        self.zoom = QSlider(Qt.Orientation.Horizontal)
        self.zoom.setRange(1, 100)
        self.zoom.setValue(1)
        self.zoom.valueChanged.connect(self._zoom_changed)
        zoom_row.addWidget(self.zoom, 1)
        self.legend = LegendWidget()
        zoom_row.addWidget(self.legend)
        self.timeline_clock = QLabel("00:00:00")
        self.timeline_clock.setObjectName("ClockLabel")
        zoom_row.addWidget(self.timeline_clock)
        timeline_layout.addLayout(zoom_row)
        center.addWidget(timeline_panel)
        root.addLayout(center, 1)

        side = QWidget()
        side.setObjectName("ArchiveSide")
        side.setFixedWidth(304)
        side_layout = QVBoxLayout(side)
        side_layout.setContentsMargins(8, 8, 8, 8)
        side_layout.setSpacing(8)

        tree_panel = QWidget()
        tree_panel.setObjectName("ArchivePanel")
        tree_layout = QVBoxLayout(tree_panel)
        tree_layout.setContentsMargins(8, 8, 8, 8)
        title = QLabel("Камеры и каналы")
        title.setObjectName("PanelTitle")
        tree_layout.addWidget(title)
        self.tree = QTreeWidget()
        self.tree.setObjectName("ArchiveTree")
        self.tree.setHeaderHidden(True)
        self.tree.setColumnCount(2)
        self.tree.setColumnWidth(0, 210)
        self.tree.setColumnWidth(1, 24)
        self.tree.setMinimumHeight(150)
        self.tree.setUniformRowHeights(True)
        self.tree.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.tree.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.tree.header().setStretchLastSection(False)
        self.tree.header().setSectionResizeMode(0, self.tree.header().ResizeMode.Stretch)
        self.tree.header().setSectionResizeMode(1, self.tree.header().ResizeMode.Fixed)
        self.tree.setItemDelegate(ColorCheckDelegate(self.tree))
        self.tree.itemChanged.connect(self._tree_changed)
        self._online_ids: set[str] = set()
        tree_layout.addWidget(self.tree, 1)
        side_layout.addWidget(tree_panel, 1)

        filter_panel = QWidget()
        filter_panel.setObjectName("ArchivePanel")
        filter_layout = QVBoxLayout(filter_panel)
        filter_layout.setContentsMargins(8, 8, 8, 8)
        filter_layout.setSpacing(6)
        kind_row = QHBoxLayout()
        kind_row.addWidget(QLabel("Тип записи"))
        self.kind_box = QComboBox()
        for key in (KIND_ALL, KIND_CONTINUOUS, KIND_MOTION, KIND_MANUAL):
            self.kind_box.addItem(KIND_LABELS[key], key)
        kind_row.addWidget(self.kind_box, 1)
        filter_layout.addLayout(kind_row)
        range_row = QHBoxLayout()
        range_row.setSpacing(6)
        start_col = QVBoxLayout()
        start_col.setSpacing(2)
        start_col.addWidget(QLabel("Начало"))
        self.start_edit = QDateTimeEdit()
        start_col.addWidget(self.start_edit)
        end_col = QVBoxLayout()
        end_col.setSpacing(2)
        end_col.addWidget(QLabel("Конец"))
        self.end_edit = QDateTimeEdit()
        end_col.addWidget(self.end_edit)
        range_row.addLayout(start_col, 1)
        range_row.addLayout(end_col, 1)
        filter_layout.addLayout(range_row)
        for edit in (self.start_edit, self.end_edit):
            edit.setDisplayFormat("dd.MM.yyyy HH:mm")
            edit.setCalendarPopup(True)
            edit.setMinimumWidth(118)
        today = datetime.now()
        self.start_edit.setDateTime(QDateTime(QDate(today.year, today.month, today.day), QTime(0, 0, 0)))
        self.end_edit.setDateTime(QDateTime(QDate(today.year, today.month, today.day), QTime(23, 59, 59)))
        self.btn_search = QPushButton("Найти записи")
        self.btn_search.setObjectName("PrimaryButton")
        self.btn_search.clicked.connect(self.search_async)
        filter_layout.addWidget(self.btn_search)
        side_layout.addWidget(filter_panel)

        event_panel = QWidget()
        event_panel.setObjectName("ArchivePanel")
        event_layout = QVBoxLayout(event_panel)
        event_layout.setContentsMargins(8, 8, 8, 8)
        event_layout.setSpacing(6)
        event_title = QLabel("События")
        event_title.setObjectName("PanelTitle")
        event_layout.addWidget(event_title)
        self.event_kind = QComboBox()
        self.event_kind.addItem("Все события", "")
        self.event_kind.addItem("Движение", "motion")
        self.event_kind.addItem("Человек", "person")
        self.event_kind.addItem("Транспорт", "vehicle")
        self.event_kind.currentIndexChanged.connect(self._reload_events)
        event_layout.addWidget(self.event_kind)
        self.event_list = QListWidget()
        self.event_list.setMinimumHeight(110)
        self.event_list.itemClicked.connect(self._jump_event)
        event_layout.addWidget(self.event_list, 1)
        self.btn_false_alarm = QPushButton("Это ложная тревога")
        self.btn_false_alarm.clicked.connect(self._mark_false_alarm)
        event_layout.addWidget(self.btn_false_alarm)
        self.btn_test_clip = QPushButton("Проверить клип")
        self.btn_test_clip.clicked.connect(self._test_clip)
        event_layout.addWidget(self.btn_test_clip)
        side_layout.addWidget(event_panel)

        calendar_panel = QWidget()
        calendar_panel.setObjectName("ArchivePanel")
        calendar_layout = QVBoxLayout(calendar_panel)
        calendar_layout.setContentsMargins(6, 6, 6, 6)
        self.calendar = RecordingCalendar()
        self.calendar.clicked.connect(self._calendar_picked)
        calendar_layout.addWidget(self.calendar)
        side_layout.addWidget(calendar_panel)
        root.addWidget(side)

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
        btn.setFixedSize(32, 32)
        set_button_icon(btn, name, "#d7faff", 18)
        return btn

    def set_online(self, camera_ids: set[str]) -> None:
        self._online_ids = set(camera_ids)
        self._fill_tree()

    def set_recording(self, channel_keys: set[str]) -> None:
        self._recording_keys = set(channel_keys)
        for cell in self.cells:
            tile = cell.get("tile")
            if tile is not None:
                tile.recording = cell["channel"].key in self._recording_keys
                tile.update()

    def open_moment(self, camera_id: str, channel_index: int, moment: datetime) -> None:
        self.set_context(self.cameras or [], str(self.storage))
        day = moment
        self.calendar.setSelectedDate(QDate(day.year, day.month, day.day))
        self.start_edit.setDateTime(QDateTime(QDate(day.year, day.month, day.day), QTime(0, 0, 0)))
        self.end_edit.setDateTime(QDateTime(QDate(day.year, day.month, day.day), QTime(23, 59, 59)))
        self.search()
        self.seek(moment)

    def set_context(self, cameras: list[Camera], storage: str) -> None:
        self.cameras = cameras
        self.storage = Path(storage)
        self._fill_tree()
        days = days_with_recordings(self.storage)
        self._apply_days(days)
        self.search()

    def set_context_async(self, cameras: list[Camera], storage: str) -> None:
        self.cameras = cameras
        self.storage = Path(storage)
        self._fill_tree()
        self.timeline_clock.setText("Чтение архива…")

        def _work() -> None:
            days = days_with_recordings(self.storage)
            self.searchReady.emit(-1, {"days": days})

        threading.Thread(target=_work, name="archive-days", daemon=True).start()

    def _apply_days(self, days) -> None:
        self.calendar.set_recorded_days(days)
        day = datetime.now()
        if days:
            latest = max(days)
            day = datetime.strptime(latest, "%Y-%m-%d")
        self.calendar.setSelectedDate(QDate(day.year, day.month, day.day))
        self.start_edit.setDateTime(QDateTime(QDate(day.year, day.month, day.day), QTime(0, 0, 0)))
        self.end_edit.setDateTime(QDateTime(QDate(day.year, day.month, day.day), QTime(23, 59, 59)))

    def search_async(self) -> None:
        self._search_gen += 1
        gen = self._search_gen
        start = self.start_edit.dateTime().toPython()
        end = self.end_edit.dateTime().toPython()
        kind = self.kind_box.currentData() or KIND_ALL
        storage = self.storage
        checked = self._checked_channels()
        layout_size = self.layout_size
        self.timeline_clock.setText("Поиск записей…")

        def _work() -> None:
            day = datetime(start.year, start.month, start.day)
            loaded = load_day_segments(storage, day, kind=kind, range_start=start, range_end=end)
            marked = days_with_recordings(storage)
            self.searchReady.emit(gen, {"loaded": loaded, "checked": checked, "layout": layout_size, "start": start, "day": day, "marked": marked})

        threading.Thread(target=_work, name="archive-search", daemon=True).start()

    def _apply_search(self, gen: int, payload: dict) -> None:
        if gen == -1:
            self._apply_days(payload.get("days") or set())
            self.search_async()
            return
        if gen != self._search_gen:
            return
        self._finish_search(payload)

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
        marked = days_with_recordings(self.storage)
        self._finish_search(
            {
                "loaded": loaded,
                "checked": self._checked_channels(),
                "layout": self.layout_size,
                "start": start,
                "day": day,
                "marked": marked,
            },
            seek_now=True,
        )

    def _finish_search(self, payload: dict, seek_now: bool = False) -> None:
        loaded = payload["loaded"]
        checked = payload["checked"]
        start = payload["start"]
        day = payload["day"]
        for player in self.players:
            player.close()
        self.cells = []
        self.players = []
        for camera, channel in checked[: int(payload.get("layout") or self.layout_size)]:
            split = len(camera.channels()) > 1
            segments = segments_for_channel(loaded, camera.id, channel.index, split=split)
            player = ArchivePlayer()
            crop = channel.crop if split else None
            player.set_segments(segments, crop)
            self.cells.append({"camera": camera, "channel": channel, "segments": segments, "player": player})
            self.players.append(player)
        self._rebuild_grid()
        rows = [
            (cell["channel"].name, cell["segments"], ROW_COLORS[index % len(ROW_COLORS)])
            for index, cell in enumerate(self.cells)
        ]
        self.timeline.set_rows(day, rows, [cell["channel"].key for cell in self.cells])
        self._reload_events()
        self.legend.set_items([(color, "") for _name, _segments, color in rows] or [
            ("#22d3ee", ""),
            ("#d946ef", ""),
            ("#f0b429", ""),
        ])
        first = None
        for cell in self.cells:
            if cell["segments"]:
                first = cell["segments"][0].started_at
                break
        marked = set(payload.get("marked") or [])
        marked.update(segment.started_at.strftime("%Y-%m-%d") for cell in self.cells for segment in cell["segments"])
        self.calendar.set_recorded_days(marked)
        moment = first or start
        if seek_now:
            self.seek(moment)
        else:
            QTimer.singleShot(0, lambda moment=moment: self.seek(moment))

    def seek(self, moment: datetime) -> None:
        self.playhead = moment
        self._hold_playhead = True
        self.timeline_clock.setText(moment.strftime("%H:%M:%S"))
        targets = self.cells if self.sync else self.cells[self.selected_index : self.selected_index + 1]
        for cell in targets:
            player: ArchivePlayer = cell["player"]
            if player.seek(moment):
                frame = player.read()
                if frame is None:
                    frame = player.read()
                tile = cell.get("tile")
                if tile is not None and frame is not None:
                    tile.set_frame(frame)
                    stamp = player.position if player.position >= moment - timedelta(seconds=2) else moment
                    tile.timestamp = stamp.strftime("%d.%m.%Y %H:%M:%S")
        self.timeline.set_playhead(self.playhead)
        self.timeline_clock.setText(self.playhead.strftime("%H:%M:%S"))
        if self.playing:
            self._start_archive_audio()

    def toggle_play(self) -> None:
        self.playing = not self.playing
        set_button_icon(self.btn_play, "pause" if self.playing else "play", "#22d3ee", 24)
        if self.playing:
            self._timer.start(self._interval_ms())
            self._start_archive_audio()
        else:
            self._timer.stop()
            self._stop_archive_audio()

    def stop(self) -> None:
        self.playing = False
        self._timer.stop()
        set_button_icon(self.btn_play, "play", "#22d3ee", 24)
        self._close_players_async()
        self._stop_archive_audio()

    def _toggle_archive_sound(self, enabled: bool) -> None:
        self.btn_mute.setText("Звук" if enabled else "Без звука")
        if self._archive_audio is not None:
            self._archive_audio.output.muted = not enabled
        if enabled and self.playing:
            self._start_archive_audio()
        elif not enabled:
            self._stop_archive_audio()

    def _set_archive_volume(self, value: int) -> None:
        if self._archive_audio is not None:
            self._archive_audio.output.volume = max(0.0, min(1.0, value / 100.0))

    def _start_archive_audio(self) -> None:
        if not self.btn_mute.isChecked() or not self.cells:
            return
        index = min(max(0, self.selected_index), len(self.cells) - 1)
        player = self.cells[index]["player"]
        segment = getattr(player, "segment", None)
        if segment is None:
            return
        from nvr.audio import StreamAudio

        self._stop_archive_audio()
        offset = max(0.0, (player.position - segment.started_at).total_seconds())
        audio = StreamAudio(str(segment.path))
        audio.output.volume = self.volume.value() / 100.0
        audio.output.muted = not self.btn_mute.isChecked()
        audio.start(offset)
        self._archive_audio = audio

    def _stop_archive_audio(self) -> None:
        audio = self._archive_audio
        self._archive_audio = None
        if audio is not None:
            audio.stop()

    def _close_players_async(self) -> None:
        players = list(self.players)
        if not players:
            return

        def _work() -> None:
            for player in players:
                try:
                    player.close()
                except Exception:
                    log.debug("Архивный декодер не закрылся сразу", exc_info=True)

        self._close_thread = threading.Thread(target=_work, name="archive-close", daemon=True)
        self._close_thread.start()

    def pause_hidden(self) -> None:
        """Уход с вкладки архива закрывает декодеры, чтобы они не держали кадры и процессор."""
        self._resume_playhead = self.playhead
        self._was_playing = self.playing
        self.stop()

    def resume_visible(self) -> None:
        if self._close_thread is not None and self._close_thread.is_alive():
            QTimer.singleShot(40, self.resume_visible)
            return
        if not self.players:
            return
        moment = getattr(self, "_resume_playhead", None) or self.playhead
        self.seek(moment)
        if getattr(self, "_was_playing", False):
            self.playing = True
            set_button_icon(self.btn_play, "pause", "#22d3ee", 24)
            self._timer.start(self._interval_ms())
        self._was_playing = False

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
        try:
            if not self.cells:
                return
            cell = self.cells[min(self.selected_index, len(self.cells) - 1)]
            frame = cell["player"].last_frame
            if frame is None:
                self._snapshot_message("Нет кадра для снимка.")
                return
            folder = Path(self.snapshot_dir)
            folder.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            path = folder / f"архив_{stamp}.jpg"
            write_image(path, frame)
            self._snapshot_message(f"Снимок сохранён: {path}")
        except Exception as exc:
            log.exception("Снимок архива не сделан")
            self._snapshot_message(f"Не удалось сохранить снимок: {exc}")

    def _snapshot_message(self, text: str) -> None:
        window = self.window()
        bar = getattr(window, "statusBar", None)
        if callable(bar):
            bar().showMessage(text, 6000)

    def set_export_enabled(self, enabled: bool) -> None:
        self.btn_export.setEnabled(enabled)

    def export_selected(self) -> None:
        if not self.btn_export.isEnabled():
            return
        if not self.cells:
            return
        cell = self.cells[min(self.selected_index, len(self.cells) - 1)]
        start = self.start_edit.dateTime().toPython()
        end = self.end_edit.dateTime().toPython()
        dest, _ = QFileDialog.getSaveFileName(self, "Экспорт", "архив.mp4", "Видео MP4 (*.mp4);;Видео MKV (*.mkv)")
        if not dest:
            return
        path = Path(dest)
        if path.suffix.lower() not in {".mp4", ".mkv"}:
            path = path.with_suffix(".mp4")
        try:
            export_interval(cell["segments"], start, end, path)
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
                reported = cell["player"].position
                # Пока плеер не догнал выбранное время, ползунок остаётся на месте.
                if not self._hold_playhead or reported + timedelta(seconds=2) >= self.playhead:
                    self.playhead = reported
                    self._hold_playhead = False
        self.timeline.set_playhead(self.playhead)
        self.timeline_clock.setText(self.playhead.strftime("%H:%M:%S"))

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
                tile.host = cell["camera"].host
                tile.show_timestamp = True
                tile.recording = cell["channel"].key in self._recording_keys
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
        rows = 1 if count <= cols else (count + cols - 1) // cols
        for i in range(16):
            self.grid.setColumnStretch(i, 0)
            self.grid.setRowStretch(i, 0)
        for i in range(cols):
            self.grid.setColumnStretch(i, 1)
        for i in range(rows):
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
        for index, camera in enumerate(self.cameras):
            color = CHECK_COLORS[index % len(CHECK_COLORS)]
            parent = QTreeWidgetItem([camera.name, ""])
            parent.setFlags(parent.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            parent.setCheckState(0, Qt.CheckState.Checked)
            parent.setData(0, Qt.ItemDataRole.UserRole, camera.id)
            parent.setData(0, CHECK_ROLE, color)
            parent.setIcon(1, _status_icon(camera.id in self._online_ids))
            self.tree.addTopLevelItem(parent)
            parent.setExpanded(True)
            for channel in camera.channels():
                child = QTreeWidgetItem([channel.name, ""])
                child.setFlags(child.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                child.setCheckState(0, Qt.CheckState.Checked)
                child.setData(0, Qt.ItemDataRole.UserRole, channel.key)
                child.setData(0, CHECK_ROLE, color)
                child.setIcon(1, _status_icon(camera.id in self._online_ids))
                parent.addChild(child)
        self.tree.blockSignals(False)

    def _checked_channels(self) -> list[tuple[Camera, VirtualChannel]]:
        checked: list[tuple[Camera, VirtualChannel]] = []
        cameras = {camera.id: camera for camera in self.cameras}
        for i in range(self.tree.topLevelItemCount()):
            parent = self.tree.topLevelItem(i)
            if parent is None:
                continue
            camera = cameras.get(parent.data(0, Qt.ItemDataRole.UserRole))
            if camera is None:
                continue
            for j in range(parent.childCount()):
                child = parent.child(j)
                if child is None or child.checkState(0) != Qt.CheckState.Checked:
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
        self.search_async()

    def _layout_changed(self) -> None:
        self.layout_size = int(self.grid_box.currentData() or 4)
        self.enlarged = False
        self.search_async()

    def _scrub(self, moment: datetime) -> None:
        self._scrub_moment = moment
        self.playhead = moment
        self.timeline_clock.setText(moment.strftime("%H:%M:%S"))
        if not self._scrub_timer.isActive():
            self._scrub_timer.start(80)

    def _flush_scrub(self) -> None:
        moment = self._scrub_moment
        if moment is not None:
            self.seek(moment)

    def _reload_events(self) -> None:
        start = self.start_edit.dateTime().toPython()
        end = self.end_edit.dateTime().toPython()
        keys = {channel.key for _camera, channel in self._checked_channels()}
        kind = str(self.event_kind.currentData() or "")
        events = filter_events(load_events(limit=4000), kind=kind, channel_keys=keys or None, start=start, end=end)
        self.timeline.set_events(events)
        self.event_list.clear()
        for event in reversed(events[-300:]):
            moment = event_moment(event)
            stamp = moment.strftime("%H:%M:%S") if moment else event.at
            label = EVENT_LABELS.get(event.kind, event.kind)
            item = QListWidgetItem(f"{stamp}  {event.channel_name}: {label}")
            item.setData(Qt.ItemDataRole.UserRole, event)
            self.event_list.addItem(item)

    def _jump_event(self, item: QListWidgetItem) -> None:
        event = item.data(Qt.ItemDataRole.UserRole)
        raw = event.at if hasattr(event, "at") else str(event or "")
        try:
            moment = datetime.fromisoformat(raw)
        except ValueError:
            return
        self.seek(moment)

    def _test_clip(self) -> None:
        if not self.players:
            QMessageBox.information(self, "Проверка клипа", "Сначала откройте запись в архиве.")
            return
        from nvr.detect.objects import ObjectDetector

        detector = ObjectDetector()
        if not detector.available:
            QMessageBox.warning(self, "Проверка клипа", detector.status_text())
            return
        player = self.players[0]
        found = 0
        checked = 0
        for _ in range(12):
            frame = player.read()
            if frame is None:
                break
            checked += 1
            found += len(detector.detect(frame, confidence=0.45, classes={"person", "vehicle"}))
        QMessageBox.information(self, "Проверка клипа", f"Проверено кадров: {checked}. Найдено объектов: {found}.")

    def _mark_false_alarm(self) -> None:
        item = self.event_list.currentItem()
        event = item.data(Qt.ItemDataRole.UserRole) if item is not None else None
        if event is None or not hasattr(event, "kind"):
            QMessageBox.information(self, "Ложная тревога", "Сначала выберите событие в списке.")
            return
        if event.kind not in ("person", "vehicle") or event.w <= 0 or event.h <= 0:
            QMessageBox.information(self, "Ложная тревога", "У этого события нет рамки, её нельзя запомнить.")
            return
        from nvr.detect.objects import Detection
        from nvr.detect.suppress import add_mask

        add_mask(event.channel_key, Detection(event.kind, event.confidence, event.x, event.y, event.w, event.h))
        QMessageBox.information(self, "Ложная тревога", "Эта область больше не будет давать тревогу на этом канале.")

    def _speed_changed(self) -> None:
        self.speed = float(self.speed_box.currentData() or 1.0)
        if self.playing:
            self._timer.start(self._interval_ms())

    def _sync_changed(self, checked: bool) -> None:
        self.sync = bool(checked)
        for box in (self.sync_box, self.sync_box_bottom):
            if box.isChecked() != self.sync:
                box.blockSignals(True)
                box.setChecked(self.sync)
                box.blockSignals(False)

    def _zoom_changed(self, value: int) -> None:
        hours = 24.0 * (1.0 - (value - 1) / 110.0)
        self.timeline.set_zoom(hours)
