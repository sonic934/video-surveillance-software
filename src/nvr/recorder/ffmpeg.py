"""Поиск FFmpeg и сборка команд записи без перекодирования."""

from __future__ import annotations

import logging
import shutil
import subprocess
import sys
from pathlib import Path

log = logging.getLogger(__name__)


def find_ffmpeg() -> str:
    bundled = _bundled_ffmpeg()
    if bundled:
        return bundled
    found = shutil.which("ffmpeg")
    if found:
        return found
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception as exc:
        raise FileNotFoundError("FFmpeg не найден. Установите FFmpeg или пакет imageio-ffmpeg.") from exc


def _bundled_ffmpeg() -> str | None:
    if getattr(sys, "frozen", False):
        base = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
        exe_dir = Path(sys.executable).parent
        candidates = [
            base / "ffmpeg.exe",
            base / "ffmpeg",
            exe_dir / "ffmpeg.exe",
            exe_dir / "ffmpeg",
            exe_dir / "_internal" / "ffmpeg.exe",
            exe_dir / "_internal" / "ffmpeg",
        ]
        for path in candidates:
            if path.exists():
                return str(path)
    return None


def probe_ok() -> bool:
    try:
        exe = find_ffmpeg()
        subprocess.run([exe, "-version"], capture_output=True, check=False, timeout=8)
        return True
    except Exception:
        return False


def build_record_command(
    ffmpeg: str,
    rtsp_url: str,
    output_pattern: str,
    segment_seconds: int,
    container: str = "mkv",
) -> list[str]:
    container = "mp4" if container == "mp4" else "mkv"
    command = [
        ffmpeg,
        "-hide_banner",
        "-loglevel",
        "error",
    ]
    if str(rtsp_url).lower().startswith("rtsp://"):
        command += ["-rtsp_transport", "tcp"]
    elif not str(rtsp_url).lower().startswith(("http://", "https://")):
        command += ["-re", "-stream_loop", "-1"]
    command += [
        "-i",
        rtsp_url,
        "-map",
        "0",
        "-c",
        "copy",
        "-f",
        "segment",
        "-segment_time",
        str(max(30, int(segment_seconds))),
        "-reset_timestamps",
        "1",
        "-strftime",
        "1",
    ]
    if container == "mp4":
        command += ["-segment_format", "mp4", "-segment_format_options", "movflags=+faststart"]
    else:
        command += ["-segment_format", "matroska"]
    command.append(output_pattern)
    return command
