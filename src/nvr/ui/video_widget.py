"""Плитка видео: имя канала, время и индикатор REC."""

from __future__ import annotations

from datetime import datetime

import numpy as np
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPixmap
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
        painter.fillRect(self.rect(), QColor("#0d1014"))
        if self._pixmap and not self._pixmap.isNull():
            pixmap = self._pixmap
            if pixmap.width() != self.width() or pixmap.height() != self.height():
                pixmap = pixmap.scaled(
                    self.size(),
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.FastTransformation,
                )
            x = (self.width() - pixmap.width()) // 2
            y = (self.height() - pixmap.height()) // 2
            painter.drawPixmap(x, y, pixmap)
        else:
            painter.setPen(QColor("#8b929c"))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.status or "Нет сигнала")

        font = QFont()
        font.setPointSize(9)
        painter.setFont(font)
        if self.title:
            metrics_w = painter.fontMetrics().horizontalAdvance(self.title) + 16
            painter.fillRect(8, 8, metrics_w, 22, QColor(0, 0, 0, 150))
            painter.setPen(QColor("#f2f4f7"))
            painter.drawText(16, 24, self.title)
        stamp_visible = bool(self.show_timestamp and self.timestamp)
        if stamp_visible:
            tw = painter.fontMetrics().horizontalAdvance(self.timestamp) + 16
            painter.fillRect(self.width() - tw - 8, 8, tw, 22, QColor(0, 0, 0, 150))
            painter.setPen(QColor("#f2f4f7"))
            painter.drawText(self.width() - tw, 24, self.timestamp)
        if self.recording:
            rec_w = 52
            rec_x = self.width() - rec_w - 8
            rec_y = 34 if stamp_visible else 8
            painter.fillRect(rec_x, rec_y, rec_w, 20, QColor(0, 0, 0, 150))
            painter.setBrush(QColor("#e53935"))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(rec_x + 6, rec_y + 5, 10, 10)
            painter.setPen(QColor("#ff6b6b"))
            painter.drawText(rec_x + 20, rec_y + 15, "REC")
        if self.motion:
            painter.setPen(QColor("#ffca28"))
            painter.drawText(10, self.height() - 10, "движение")
        border = QColor("#2f6fed") if self.selected else QColor("#2a303a")
        painter.setPen(border)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(0, 0, self.width() - 1, self.height() - 1)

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
