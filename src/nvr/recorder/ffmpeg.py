"""Поиск FFmpeg и сборка команд записи без перекодирования."""

from __future__ import annotations

import logging
import shutil
import subprocess
import sys
from pathlib import Path

from nvr.models import CropRect
from nvr.winproc import hidden_kwargs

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
        subprocess.run(
            [exe, "-version"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            check=False,
            timeout=8,
            **hidden_kwargs(),
        )
        return True
    except Exception:
        return False


HW_ENCODERS = ("h264_qsv", "h264_nvenc", "h264_amf")
_ENCODER_CACHE: dict[str, tuple[str, str]] = {}


def crop_filter(crop: CropRect) -> str:
    """Обрезка с чётными сторонами: так кодировщик H.264 принимает кадр."""
    rect = crop.clamp()
    width = f"trunc(iw*{rect.w:.6f}/2)*2"
    height = f"trunc(ih*{rect.h:.6f}/2)*2"
    x = f"min(trunc(iw*{rect.x:.6f})\\,iw-ow)"
    y = f"min(trunc(ih*{rect.y:.6f})\\,ih-oh)"
    return f"crop={width}:{height}:{x}:{y}"


def encoder_args(encoder: str) -> list[str]:
    if encoder == "h264_nvenc":
        return ["-c:v", "h264_nvenc", "-preset", "p4", "-rc", "vbr", "-cq", "23", "-b:v", "0", "-pix_fmt", "yuv420p"]
    if encoder == "h264_qsv":
        return ["-c:v", "h264_qsv", "-preset", "veryfast", "-global_quality", "23", "-pix_fmt", "nv12"]
    if encoder == "h264_amf":
        return ["-c:v", "h264_amf", "-quality", "speed", "-rc", "cqp", "-qp_i", "23", "-qp_p", "23"]
    return ["-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p"]


def _ffmpeg_candidates() -> list[str]:
    found: list[str] = []
    for item in (_bundled_ffmpeg(), shutil.which("ffmpeg")):
        if item and item not in found:
            found.append(item)
    try:
        import imageio_ffmpeg

        exe = imageio_ffmpeg.get_ffmpeg_exe()
        if exe and exe not in found:
            found.append(exe)
    except Exception:
        pass
    return found


def _encoder_works(ffmpeg: str, encoder: str) -> bool:
    command = [
        ffmpeg,
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "lavfi",
        "-i",
        "color=c=black:s=64x64:r=10:d=0.3",
        *encoder_args(encoder),
        "-frames:v",
        "2",
        "-f",
        "null",
        "-",
    ]
    try:
        result = subprocess.run(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            timeout=6,
            check=False,
            **hidden_kwargs(),
        )
    except Exception:
        return False
    return result.returncode == 0


def select_encode_ffmpeg() -> tuple[str, str]:
    """Возвращает ffmpeg и кодировщик для записи канала.

    Сначала пробует аппаратные h264_qsv, h264_nvenc и h264_amf, иначе libx264.
    Результат кэшируется на время работы программы.
    """
    cached = _ENCODER_CACHE.get("choice")
    if cached:
        return cached
    candidates = _ffmpeg_candidates()
    if not candidates:
        raise FileNotFoundError("FFmpeg не найден. Установите FFmpeg или пакет imageio-ffmpeg.")
    if sys.platform == "win32":
        for ffmpeg in candidates:
            for encoder in HW_ENCODERS:
                if _encoder_works(ffmpeg, encoder):
                    choice = (ffmpeg, encoder)
                    _ENCODER_CACHE["choice"] = choice
                    log.info("Кодировщик каналов: %s (%s)", encoder, ffmpeg)
                    return choice
    ffmpeg = candidates[0]
    if not _encoder_works(ffmpeg, "libx264"):
        for other in candidates[1:]:
            if _encoder_works(other, "libx264"):
                ffmpeg = other
                break
    choice = (ffmpeg, "libx264")
    _ENCODER_CACHE["choice"] = choice
    log.info("Кодировщик каналов: libx264 (%s)", ffmpeg)
    return choice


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
        # У RTSP-демультиплексора ffmpeg таймаут задаётся опцией timeout, не rw_timeout.
        command += ["-rtsp_transport", "tcp", "-timeout", "5000000", "-rw_timeout", "5000000"]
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
        "-flush_packets",
        "1",
    ]
    if container == "mp4":
        # Фрагментированный MP4 читается, пока сегмент ещё пишется.
        # flush_packets нужен именно дочернему muxer сегмента: иначе файл остаётся пустым до конца записи.
        command += [
            "-segment_format",
            "mp4",
            "-segment_format_options",
            "movflags=+frag_keyframe+empty_moov+default_base_moof:flush_packets=1",
        ]
    else:
        command += [
            "-segment_format",
            "matroska",
            "-segment_format_options",
            "flush_packets=1",
        ]
    command.append(output_pattern)
    return command


def build_channel_record_command(
    ffmpeg: str,
    source_url: str,
    output_pattern: str,
    segment_seconds: int,
    crop: CropRect,
    encoder: str,
    container: str = "mkv",
) -> list[str]:
    """Пишет один виртуальный канал: обрезка кадра и перекодирование."""
    container = "mp4" if container == "mp4" else "mkv"
    command = [
        ffmpeg,
        "-hide_banner",
        "-loglevel",
        "error",
    ]
    if str(source_url).lower().startswith("rtsp://"):
        command += ["-rtsp_transport", "tcp", "-timeout", "5000000", "-rw_timeout", "5000000"]
    elif not str(source_url).lower().startswith(("http://", "https://")):
        command += ["-re", "-stream_loop", "-1"]
    command += [
        "-i",
        source_url,
        "-map",
        "0:v:0",
        "-an",
        "-vf",
        crop_filter(crop),
        *encoder_args(encoder),
        "-f",
        "segment",
        "-segment_time",
        str(max(30, int(segment_seconds))),
        "-reset_timestamps",
        "1",
        "-strftime",
        "1",
        "-flush_packets",
        "1",
    ]
    if container == "mp4":
        command += [
            "-segment_format",
            "mp4",
            "-segment_format_options",
            "movflags=+frag_keyframe+empty_moov+default_base_moof:flush_packets=1",
        ]
    else:
        command += [
            "-segment_format",
            "matroska",
            "-segment_format_options",
            "flush_packets=1",
        ]
    command.append(output_pattern)
    return command
