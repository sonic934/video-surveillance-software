"""Рисование линии прохода или зоны на кадре канала."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QVBoxLayout, QWidget

from nvr.models import CropRect, VisitLine
from nvr.ui.video_widget import ndarray_to_qimage


class DrawCanvas(QWidget):
    changed = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setMinimumSize(480, 270)
        self._pixmap: QPixmap | None = None
        self.mode = "line"
        self.points: list[tuple[float, float]] = []
        self.zone = CropRect(0.2, 0.2, 0.6, 0.6)
        self._drag_start: tuple[float, float] | None = None

    def set_frame(self, frame) -> None:
        image = ndarray_to_qimage(frame) if frame is not None else QImage()
        self._pixmap = QPixmap.fromImage(image) if not image.isNull() else None
        self.update()

    def set_line(self, line: VisitLine) -> None:
        self.mode = "line"
        self.points = [(line.x1, line.y1), (line.x2, line.y2)]
        self.update()

    def set_zone(self, zone: CropRect) -> None:
        self.mode = "zone"
        self.zone = zone.clamp()
        self.update()

    def line(self) -> VisitLine:
        if len(self.points) >= 2:
            (x1, y1), (x2, y2) = self.points[0], self.points[1]
            return VisitLine(x1, y1, x2, y2).clamp()
        return VisitLine()

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#0b0e13"))
        body = self.rect().adjusted(4, 4, -4, -4)
        if self._pixmap and not self._pixmap.isNull():
            scaled = self._pixmap.scaled(body.size(), Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
            x = body.x() + (body.width() - scaled.width()) // 2
            y = body.y() + (body.height() - scaled.height()) // 2
            painter.drawPixmap(x, y, scaled)
            self._draw_box = (x, y, scaled.width(), scaled.height())
        else:
            painter.setPen(QColor("#8ea0b5"))
            painter.drawText(body, Qt.AlignmentFlag.AlignCenter, "Кадр появится, когда канал в эфире.\nМожно кликнуть по пустому полю.")
            self._draw_box = (body.x(), body.y(), body.width(), body.height())
        painter.setPen(QPen(QColor("#f0b429"), 3))
        if self.mode == "line" and len(self.points) >= 1:
            x, y, w, h = self._draw_box
            pts = [(x + px * w, y + py * h) for px, py in self.points]
            if len(pts) == 1:
                painter.drawEllipse(int(pts[0][0]) - 4, int(pts[0][1]) - 4, 8, 8)
            else:
                painter.drawLine(int(pts[0][0]), int(pts[0][1]), int(pts[1][0]), int(pts[1][1]))
        if self.mode == "zone":
            x, y, w, h = self._draw_box
            painter.setPen(QPen(QColor("#38bdf8"), 2))
            painter.drawRect(
                int(x + self.zone.x * w),
                int(y + self.zone.y * h),
                int(self.zone.w * w),
                int(self.zone.h * h),
            )

    def mousePressEvent(self, event) -> None:  # noqa: N802
        pos = self._norm(event.position().x(), event.position().y())
        if pos is None:
            return
        if self.mode == "line":
            if len(self.points) >= 2:
                self.points = [pos]
            else:
                self.points.append(pos)
        else:
            self._drag_start = pos
            self.zone = CropRect(pos[0], pos[1], 0.05, 0.05)
        self.update()
        self.changed.emit()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self.mode != "zone" or self._drag_start is None:
            return
        pos = self._norm(event.position().x(), event.position().y())
        if pos is None:
            return
        x1, y1 = self._drag_start
        x2, y2 = pos
        self.zone = CropRect(min(x1, x2), min(y1, y2), abs(x2 - x1), abs(y2 - y1)).clamp()
        self.update()
        self.changed.emit()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        self._drag_start = None

    def _norm(self, x: float, y: float) -> tuple[float, float] | None:
        box = getattr(self, "_draw_box", None)
        if not box:
            return None
        bx, by, bw, bh = box
        if bw <= 1 or bh <= 1:
            return None
        return (min(1.0, max(0.0, (x - bx) / bw)), min(1.0, max(0.0, (y - by) / bh)))


class VisitDrawDialog(QDialog):
    def __init__(self, title: str, frame=None, line: VisitLine | None = None, zone: CropRect | None = None, mode: str = "line", parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        layout = QVBoxLayout(self)
        hint = QLabel(
            "Линия: щёлкните начало и конец у калитки или двери. "
            "Зона: протяните прямоугольник. Сторона «внутри» переключается в карточке камеры."
        )
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.canvas = DrawCanvas()
        self.canvas.mode = mode
        if frame is not None:
            self.canvas.set_frame(frame)
        if mode == "zone":
            self.canvas.set_zone(zone or CropRect(0.2, 0.2, 0.6, 0.6))
        else:
            self.canvas.set_line(line or VisitLine())
        layout.addWidget(self.canvas, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.resize(720, 480)
