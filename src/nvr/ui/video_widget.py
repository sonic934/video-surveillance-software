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

    def __init__(self, channel_key: str = "", parent=None) -> None:
        super().__init__(parent)
        self.channel_key = channel_key
        self.title = ""
        self.status = ""
        self.recording = False
        self.motion = False
        self.selected = False
        self.timestamp = ""
        self.show_timestamp = False
        self._pixmap: QPixmap | None = None
        self.setMinimumSize(80, 45)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMouseTracking(True)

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

        font = QFont()
        font.setPointSize(9)
        painter.setFont(font)
        if self.title:
            metrics_w = painter.fontMetrics().horizontalAdvance(self.title) + 16
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(8, 12, 18, 180))
            painter.drawRoundedRect(10, 10, metrics_w, 22, 6, 6)
            painter.setPen(QColor("#f4fbff"))
            painter.drawText(18, 26, self.title)
        stamp_visible = bool(self.show_timestamp and self.timestamp)
        if stamp_visible:
            tw = painter.fontMetrics().horizontalAdvance(self.timestamp) + 18
            chip_x = max(8, self.width() - tw - 10)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(8, 12, 18, 180))
            painter.drawRoundedRect(chip_x, 10, tw, 22, 6, 6)
            painter.setPen(QColor("#e7eef7"))
            painter.drawText(chip_x + 9, 26, self.timestamp)
        if self.recording:
            rec_w = 58
            rec_x = self.width() - rec_w - 10
            rec_y = 38 if stamp_visible else 10
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(8, 12, 18, 180))
            painter.drawRoundedRect(rec_x, rec_y, rec_w, 20, 6, 6)
            painter.setBrush(QColor("#ff4d5e"))
            painter.drawEllipse(rec_x + 7, rec_y + 5, 10, 10)
            painter.setPen(QColor("#ff8b96"))
            painter.drawText(rec_x + 22, rec_y + 15, "REC")
        if self.motion:
            painter.setPen(QColor("#f0b429"))
            painter.drawText(12, self.height() - 12, "движение")
        if self.selected:
            painter.setPen(QPen(QColor(34, 211, 238, 70), 6))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(self.rect().adjusted(3, 3, -4, -4), 8, 8)
            painter.setPen(QPen(QColor("#22d3ee"), 2))
            painter.drawRoundedRect(self.rect().adjusted(2, 2, -3, -3), 8, 8)
        else:
            painter.setPen(QPen(QColor("#243244"), 1))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(self.rect().adjusted(1, 1, -2, -2), 8, 8)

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
