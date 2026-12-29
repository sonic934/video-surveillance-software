"""Чтение и запись медиа с путями в Unicode.

На Windows cv2.imwrite, cv2.imread и иногда VideoCapture открывают файл
через ANSI-пути и молча не работают, если в пути есть кириллица.
"""

from __future__ import annotations

import sys
from pathlib import Path

import cv2
import numpy as np


def write_image(path: str | Path, frame: np.ndarray) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    suffix = target.suffix.lower() or ".jpg"
    if suffix not in {".jpg", ".jpeg", ".png", ".bmp", ".webp"}:
        suffix = ".jpg"
    ok, encoded = cv2.imencode(suffix, frame)
    if not ok:
        raise OSError(f"Не удалось закодировать изображение {target.name}")
    encoded.tofile(str(target))
    if not target.exists() or target.stat().st_size <= 0:
        raise OSError(f"Файл снимка не записан: {target}")


def read_image(path: str | Path) -> np.ndarray | None:
    target = Path(path)
    if not target.exists():
        return None
    data = np.fromfile(str(target), dtype=np.uint8)
    if data.size == 0:
        return None
    return cv2.imdecode(data, cv2.IMREAD_COLOR)


def open_capture(source: str) -> cv2.VideoCapture:
    """Открывает RTSP или локальный файл, в том числе с кириллицей в пути."""
    capture = cv2.VideoCapture(source, cv2.CAP_FFMPEG)
    if capture.isOpened():
        return capture
    capture.release()
    capture = cv2.VideoCapture(source)
    if capture.isOpened():
        return capture
    capture.release()
    short = _windows_short_path(source)
    if short and short != source:
        capture = cv2.VideoCapture(short, cv2.CAP_FFMPEG)
        if capture.isOpened():
            return capture
        capture.release()
        capture = cv2.VideoCapture(short)
    return capture


def _windows_short_path(path: str) -> str:
    if sys.platform != "win32" or "://" in path:
        return ""
    try:
        import ctypes

        buffer = ctypes.create_unicode_buffer(32768)
        length = ctypes.windll.kernel32.GetShortPathNameW(path, buffer, len(buffer))
        if length:
            return buffer.value
    except Exception:
        return ""
    return ""
