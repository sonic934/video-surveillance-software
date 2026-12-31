"""Плитка видео: имя канала, время и индикатор REC."""

from __future__ import annotations

from datetime import datetime

import numpy as np
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QSizePolicy, QWidget


def ndarray_to_qimage(frame: np.ndarray, *, rgb: bool = False) -> QImage:
    if frame is None or frame.size == 0:
        return QImage()
    if frame.ndim == 2:
        height, width = frame.shape
        image = QImage(frame.data, width, height, width, QImage.Format.Format_Grayscale8)
        return image.copy()
    source = frame if rgb else frame[:, :, ::-1]
    contiguous = np.ascontiguousarray(source)
    height, width, _ = contiguous.shape
    bytes_per_line = 3 * width
    image = QImage(contiguous.data, width, height, bytes_per_line, QImage.Format.Format_RGB888)
    return image.copy()


class VideoWidget(QWidget):
    clicked = Signal(str)
    doubleClicked = Signal(str)
    contextMenuRequested = Signal(str, object)
    speakerClicked = Signal(str)

    def __init__(self, channel_key: str = "", parent=None) -> None:
        super().__init__(parent)
        self.channel_key = channel_key
        self.title = ""
        self.status = ""
        self.recording = False
        self.record_health = "off"
        self.motion = False
        self.selected = False
        self.timestamp = ""
        self.show_timestamp = False
        self.host = ""
        self._pixmap: QPixmap | None = None
        self.overlays: list[tuple] = []
        self.audible = False
        self.audio_level = -120.0
        from PySide6.QtWidgets import QPushButton

        self.btn_speaker = QPushButton("Звук", self)
        self.btn_speaker.setFixedSize(52, 22)
        self.btn_speaker.clicked.connect(self._speaker)
        self.setMinimumSize(80, 45)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMouseTracking(True)

    def _speaker(self) -> None:
        if self.channel_key:
            self.speakerClicked.emit(self.channel_key)

    def set_audible(self, audible: bool, level_db: float = -120.0) -> None:
        self.audible = audible
        self.audio_level = level_db
        self.btn_speaker.setText("Звук вкл" if audible else "Звук")
        self.update()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self.btn_speaker.move(max(4, self.width() - 60), max(4, self.height() - 28))

    def set_frame(self, frame: np.ndarray | None) -> None:
        self._show_image(ndarray_to_qimage(frame) if frame is not None else QImage())

    def set_rgb_frame(self, frame: np.ndarray | None) -> None:
        """Кадр уже обрезан, уменьшен и переведён в RGB рабочим потоком."""
        self._show_image(ndarray_to_qimage(frame, rgb=True) if frame is not None else QImage())

    def set_ready_image(self, image: QImage | None) -> None:
        """Готовый кадр размера плитки. GUI только создаёт pixmap и рисует."""
        if image is None or image.isNull():
            return
        self._show_image(image)

    def _show_image(self, image: QImage) -> None:
        if image.isNull():
            return
        self._pixmap = QPixmap.fromImage(image)
        self.timestamp = datetime.now().strftime("%d.%m.%Y-%H:%M:%S")
        self.update()

    def clear_frame(self) -> None:
        self._pixmap = None
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.fillRect(self.rect(), QColor("#0b0e13"))
        body = self.rect().adjusted(2, 2, -3, -3)
        painter.setClipRect(body)
        if self._pixmap and not self._pixmap.isNull():
            pixmap = self._pixmap
            if pixmap.width() != body.width() or pixmap.height() != body.height():
                pixmap = pixmap.scaled(
                    body.size(),
                    Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                    Qt.TransformationMode.FastTransformation,
                )
            x = body.x() + (body.width() - pixmap.width()) // 2
            y = body.y() + (body.height() - pixmap.height()) // 2
            painter.drawPixmap(x, y, pixmap)
        else:
            painter.setPen(QColor("#8ea0b5"))
            painter.drawText(body, Qt.AlignmentFlag.AlignCenter, self.status or "Нет сигнала")
        painter.setClipping(False)
        if self.overlays and self._pixmap and not self._pixmap.isNull():
            self._paint_overlays(painter, body, x, y, pixmap.width(), pixmap.height())

        font = QFont()
        font.setPointSize(9)
        painter.setFont(font)
        right = self._header_right()
        right_w = painter.fontMetrics().horizontalAdvance(right) + 16 if right else 0
        right_limit = self.width() - right_w - 16 if right else self.width() - 12
        title_w = 0
        if self.title:
            title_w = painter.fontMetrics().horizontalAdvance(self.title)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(8, 12, 18, 170))
            painter.drawRoundedRect(8, 8, min(title_w + 12, max(24, right_limit - 16)), 22, 6, 6)
            painter.setPen(QColor("#f4fbff"))
            painter.drawText(14, 24, self.title)
        health = self.record_health
        if health in ("", "off") and self.recording:
            health = "ok"
        if self.recording or health in ("stalled", "error", "starting"):
            rec_x = 18 + title_w
            rec_y = 10
            badge = "REC"
            color = QColor("#ff3b4e")
            width = 42
            if health == "starting":
                badge = "REC…"
                color = QColor("#d97706")
                width = 52
            elif health in ("stalled", "error"):
                badge = "НЕТ REC"
                color = QColor("#b91c1c")
                width = 68
            if rec_x + width + 2 >= right_limit:
                # Метка времени и адрес не должны прятать индикатор записи.
                rec_x = 8
                rec_y = max(32, self.height() - 28)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(color)
            painter.drawRoundedRect(rec_x, rec_y, width, 18, 4, 4)
            painter.setPen(QColor("#ffffff"))
            painter.drawText(rec_x + 7, rec_y + 13, badge)
        if right:
            chip_x = max(8, self.width() - right_w - 8)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(8, 12, 18, 190))
            painter.drawRoundedRect(chip_x, 8, right_w, 22, 6, 6)
            painter.setPen(QColor("#e7eef7"))
            painter.drawText(chip_x + 8, 24, right)
        if self.motion:
            painter.setPen(QColor("#f0b429"))
            painter.drawText(12, self.height() - 12, "движение")
        if self.selected:
            painter.setPen(QPen(QColor(56, 189, 248, 90), 8))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(self.rect().adjusted(4, 4, -5, -5), 10, 10)
            painter.setPen(QPen(QColor("#38bdf8"), 2))
            painter.drawRoundedRect(self.rect().adjusted(2, 2, -3, -3), 10, 10)
        else:
            painter.setPen(QPen(QColor("#243244"), 1))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(self.rect().adjusted(1, 1, -2, -2), 10, 10)

    def _header_right(self) -> str:
        host = self.host.strip()
        if host in ("", "demo"):
            host = ""
        stamp = self.timestamp if self.show_timestamp else ""
        if host and stamp:
            return f"{host}  {stamp}"
        return stamp or host

    def _paint_overlays(self, painter: QPainter, body, x: int, y: int, width: int, height: int) -> None:
        for kind, confidence, bx, by, bw, bh, track_id in self.overlays:
            color = QColor("#28b428") if kind == "person" else QColor("#2890dc")
            painter.setPen(QPen(color, 2))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            rx = x + int(bx * width)
            ry = y + int(by * height)
            painter.drawRect(rx, ry, max(2, int(bw * width)), max(2, int(bh * height)))
            label = "человек" if kind == "person" else "транспорт"
            painter.drawText(rx, max(body.y() + 12, ry - 4), f"#{track_id} {label} {confidence:.2f}")

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self.channel_key)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.doubleClicked.emit(self.channel_key)

    def contextMenuEvent(self, event) -> None:  # noqa: N802
        if self.channel_key:
            self.clicked.emit(self.channel_key)
            self.contextMenuRequested.emit(self.channel_key, event.globalPos())
            event.accept()
