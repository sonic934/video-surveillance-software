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


def grab_rtsp_frame(url: str, timeout: float = 8.0) -> np.ndarray | None:
    """Берёт один свежий кадр с RTSP через FFmpeg, если живой кадр ещё не готов."""
    if not url:
        return None
    import subprocess

    from nvr.recorder.ffmpeg import find_ffmpeg
    from nvr.winproc import hidden_kwargs

    command = [
        find_ffmpeg(),
        "-hide_banner",
        "-loglevel",
        "error",
        "-rtsp_transport",
        "tcp",
        "-i",
        url,
        "-frames:v",
        "1",
        "-f",
        "image2pipe",
        "-vcodec",
        "mjpeg",
        "pipe:1",
    ]
    try:
        result = subprocess.run(command, capture_output=True, timeout=timeout, **hidden_kwargs())
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0 or not result.stdout:
        return None
    data = np.frombuffer(result.stdout, dtype=np.uint8)
    frame = cv2.imdecode(data, cv2.IMREAD_COLOR)
    if frame is None or frame.size == 0:
        return None
    return frame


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
