"""Вкладка журнала: кто пришёл и кто ушёл."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import threading

from PySide6.QtCore import QDate, QDateTime, QTime, Qt, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QComboBox,
    QDateTimeEdit,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from nvr.journal import export_csv, export_html, filter_visits, load_visits, visit_moment
from nvr.models import Camera


class JournalWidget(QWidget):
    openMoment = Signal(str, int, object)
    loaded = Signal(int, object)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.cameras: list[Camera] = []
        self._reload_gen = 0
        self.loaded.connect(self._apply_loaded)
        layout = QVBoxLayout(self)
        filters = QHBoxLayout()
        self.start = QDateTimeEdit(QDateTime(QDate.currentDate(), QTime(0, 0, 0)))
        self.end = QDateTimeEdit(QDateTime(QDate.currentDate(), QTime(23, 59, 59)))
        self.start.setCalendarPopup(True)
        self.end.setCalendarPopup(True)
        self.kind = QComboBox()
        self.kind.addItem("Все типы", "")
        self.kind.addItem("Человек", "person")
        self.kind.addItem("Транспорт", "vehicle")
        self.kind.addItem("Громкий звук", "sound")
        self.direction = QComboBox()
        self.direction.addItem("Все направления", "")
        for item in ("появился", "ушёл", "проехал", "вошёл", "вышел", "заехал", "выехал"):
            self.direction.addItem(item, item)
        self.channel = QComboBox()
        self.channel.addItem("Все каналы", "")
        self.btn_refresh = QPushButton("Показать")
        self.btn_csv = QPushButton("CSV")
        self.btn_html = QPushButton("HTML")
        self.btn_refresh.clicked.connect(self.reload)
        self.btn_csv.clicked.connect(lambda: self._export("csv"))
        self.btn_html.clicked.connect(lambda: self._export("html"))
        for widget in (self.start, self.end, self.kind, self.direction, self.channel, self.btn_refresh, self.btn_csv, self.btn_html):
            filters.addWidget(widget)
        layout.addLayout(filters)
        body = QHBoxLayout()
        self.list = QListWidget()
        self.list.itemDoubleClicked.connect(self._open_item)
        self.preview = QLabel("Снимок прохода")
        self.preview.setMinimumWidth(280)
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.list.currentItemChanged.connect(self._show_item)
        body.addWidget(self.list, 1)
        body.addWidget(self.preview)
        layout.addLayout(body, 1)
        self.btn_false_alarm = QPushButton("Это ложная тревога")
        self.btn_false_alarm.clicked.connect(self._mark_false_alarm)
        layout.addWidget(self.btn_false_alarm)
        self.hint = QLabel("Двойной щелчок открывает архив на этом моменте.")
        layout.addWidget(self.hint)

    def set_cameras(self, cameras: list[Camera]) -> None:
        self.cameras = list(cameras)
        current = self.channel.currentData()
        self.channel.blockSignals(True)
        self.channel.clear()
        self.channel.addItem("Все каналы", "")
        for camera in self.cameras:
            for channel in camera.channels():
                self.channel.addItem(channel.name, channel.key)
        index = max(0, self.channel.findData(current))
        self.channel.setCurrentIndex(index)
        self.channel.blockSignals(False)

    def reload(self) -> None:
        self._reload_gen += 1
        gen = self._reload_gen
        self.hint.setText("Загрузка журнала…")
        query = {
            "start": self.start.dateTime().toPython(),
            "end": self.end.dateTime().toPython(),
            "key": str(self.channel.currentData() or ""),
            "kind": str(self.kind.currentData() or ""),
            "direction": str(self.direction.currentData() or ""),
            "backfill": not getattr(self, "_backfilled", False),
        }
        threading.Thread(target=self._reload_worker, args=(gen, query), name="journal-load", daemon=True).start()

    def _reload_worker(self, gen: int, query: dict) -> None:
        from nvr.journal import backfill_from_events

        if query.get("backfill"):
            try:
                backfill_from_events()
            except Exception:
                pass
        key = str(query.get("key") or "")
        events = filter_visits(
            load_visits(),
            kind=str(query.get("kind") or ""),
            direction=str(query.get("direction") or ""),
            channel_keys={key} if key else None,
            start=query.get("start"),
            end=query.get("end"),
        )
        self.loaded.emit(gen, events)

    def _apply_loaded(self, gen: int, events) -> None:
        if gen != self._reload_gen:
            return
        self._backfilled = True
        self.list.clear()
        for event in reversed(events):
            moment = visit_moment(event)
            stamp = moment.strftime("%d.%m %H:%M:%S") if moment else event.at
            kind = {"person": "человек", "vehicle": "транспорт", "sound": "звук"}.get(event.kind, event.kind)
            item = QListWidgetItem(f"{stamp}  {event.channel_name}: {kind} {event.direction}")
            item.setData(Qt.ItemDataRole.UserRole, event)
            self.list.addItem(item)
        if self.list.count() == 0:
            self.hint.setText(
                "За этот период в журнале пусто. Запись появится, когда камера подтвердит человека или транспорт. "
                "Линию прохода рисовать не обязательно: без неё журнал пишет «появился», «ушёл» и «проехал». "
                "Если линия или зона уже нарисованы, дополнительно пишутся «вошёл» и «вышел»."
            )
            self.preview.setText("Снимок прохода")
        else:
            self.hint.setText("Двойной щелчок открывает архив на этом моменте.")

    def _show_item(self, item: QListWidgetItem | None, _prev=None) -> None:
        if item is None:
            return
        event = item.data(Qt.ItemDataRole.UserRole)
        path = Path(getattr(event, "snapshot", "") or "")
        if path.exists():
            pix = QPixmap(str(path))
            self.preview.setPixmap(pix.scaled(self.preview.size(), Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
        else:
            self.preview.setText("Снимка нет")

    def _open_item(self, item: QListWidgetItem) -> None:
        event = item.data(Qt.ItemDataRole.UserRole)
        moment = visit_moment(event)
        if moment is None:
            return
        index = 0
        if ":" in event.channel_key:
            try:
                index = int(event.channel_key.split(":")[-1])
            except ValueError:
                index = 0
        self.openMoment.emit(event.camera_id, index, moment)

    def _mark_false_alarm(self) -> None:
        item = self.list.currentItem()
        event = item.data(Qt.ItemDataRole.UserRole) if item is not None else None
        if event is None:
            self.hint.setText("Сначала выберите запись журнала.")
            return
        if getattr(event, "w", 0) <= 0 or getattr(event, "h", 0) <= 0:
            self.hint.setText("У этой записи нет рамки, её нельзя запомнить.")
            return
        from nvr.detect.objects import Detection
        from nvr.detect.suppress import add_mask

        add_mask(event.channel_key, Detection(event.kind, event.confidence, event.x, event.y, event.w, event.h))
        self.hint.setText("Эта область больше не будет давать тревогу на этом канале.")

    def _export(self, kind: str) -> None:
        start = self.start.dateTime().toPython()
        end = self.end.dateTime().toPython()
        key = str(self.channel.currentData() or "")
        events = filter_visits(
            load_visits(),
            kind=str(self.kind.currentData() or ""),
            direction=str(self.direction.currentData() or ""),
            channel_keys={key} if key else None,
            start=start,
            end=end,
        )
        suffix = "csv" if kind == "csv" else "html"
        path, _filter = QFileDialog.getSaveFileName(self, "Экспорт журнала", f"журнал.{suffix}", f"*.{suffix}")
        if not path:
            return
        if kind == "csv":
            export_csv(events, Path(path))
        else:
            export_html(events, Path(path))
