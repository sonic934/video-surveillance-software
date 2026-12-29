"""Загрузка встроенных SVG-иконок."""

from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtCore import QByteArray, QSize, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer


def icons_dir() -> Path:
    if getattr(sys, "frozen", False):
        base = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
        for candidate in (base / "nvr" / "ui" / "icons", base / "icons", Path(sys.executable).parent / "_internal" / "nvr" / "ui" / "icons"):
            if candidate.exists():
                return candidate
    return Path(__file__).resolve().parent / "icons"


def svg_icon(name: str, color: str = "#22d3ee", size: int = 18) -> QIcon:
    path = icons_dir() / f"{name}.svg"
    try:
        raw = path.read_text(encoding="utf-8").replace("currentColor", color)
    except OSError:
        return QIcon()
    renderer = QSvgRenderer(QByteArray(raw.encode("utf-8")))
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    renderer.render(painter)
    painter.end()
    icon = QIcon(pixmap)
    icon.addPixmap(pixmap)
    return icon


def set_button_icon(button, name: str, color: str = "#d7faff", size: int = 18) -> None:
    button.setIcon(svg_icon(name, color, size))
    button.setIconSize(QSize(size, size))
