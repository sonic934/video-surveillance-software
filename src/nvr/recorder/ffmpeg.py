"""Поиск FFmpeg и сборка команд записи без перекодирования."""

from __future__ import annotations

import logging
import re
import shutil
import subprocess
import sys
import threading
from pathlib import Path

from nvr.models import CropRect
from nvr.winproc import hidden_kwargs

log = logging.getLogger(__name__)

_OPTION_LINE = re.compile(r"^\s+-([A-Za-z0-9_]+)\b")
_REJECTED_OPTION = re.compile(
    r"(?:Option\s+(\S+)\s+not found|Unrecognized option '([^']+)')",
    re.IGNORECASE,
)
_PROBE_LOCK = threading.Lock()
_RTSP_OPTIONS: dict[str, frozenset[str]] = {}
_REJECTED_OPTIONS: dict[str, set[str]] = {}
_VERSION_LOGGED: set[str] = set()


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


def log_ffmpeg_version(ffmpeg: str) -> None:
    """Пишет версию ffmpeg один раз: по журналу видно, какой бинарник пишет архив."""
    if ffmpeg in _VERSION_LOGGED:
        return
    _VERSION_LOGGED.add(ffmpeg)
    try:
        result = subprocess.run(
            [ffmpeg, "-hide_banner", "-version"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=8,
            check=False,
            **hidden_kwargs(),
        )
        text = (result.stdout or b"").decode("utf-8", errors="replace").splitlines()
        first = text[0].strip() if text else "версия неизвестна"
    except Exception:
        first = "версия неизвестна"
    log.info("FFmpeg: %s (%s)", first, ffmpeg)


def rtsp_demuxer_options(ffmpeg: str) -> frozenset[str]:
    """Имена опций RTSP-демультиплексора у конкретного ffmpeg. Результат кэшируется."""
    cached = _RTSP_OPTIONS.get(ffmpeg)
    if cached is not None:
        return cached
    with _PROBE_LOCK:
        cached = _RTSP_OPTIONS.get(ffmpeg)
        if cached is not None:
            return cached
        names: set[str] = set()
        try:
            result = subprocess.run(
                [ffmpeg, "-hide_banner", "-h", "demuxer=rtsp"],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=8,
                check=False,
                **hidden_kwargs(),
            )
            text = (result.stdout or b"").decode("utf-8", errors="replace")
            text += "\n" + (result.stderr or b"").decode("utf-8", errors="replace")
            for line in text.splitlines():
                match = _OPTION_LINE.match(line)
                if match:
                    names.add(match.group(1))
        except Exception:
            log.warning("Не удалось прочитать опции RTSP у %s", ffmpeg, exc_info=True)
        found = frozenset(names)
        _RTSP_OPTIONS[ffmpeg] = found
        return found


def rejected_rtsp_option(text: str) -> str | None:
    """Имя опции из сообщения ffmpeg «Option … not found» или «Unrecognized option»."""
    match = _REJECTED_OPTION.search(text or "")
    if not match:
        return None
    name = match.group(1) or match.group(2) or ""
    return name.lstrip("-") or None


def remember_rejected_rtsp_option(ffmpeg: str, text: str) -> str | None:
    name = rejected_rtsp_option(text)
    if not name:
        return None
    with _PROBE_LOCK:
        _REJECTED_OPTIONS.setdefault(ffmpeg, set()).add(name)
    log.warning("FFmpeg %s не принимает опцию %s, дальше без неё", ffmpeg, name)
    return name


def rtsp_input_args(ffmpeg: str, timeout_us: int = 5_000_000) -> list[str]:
    """Опции входа RTSP, которые принимает этот ffmpeg.

    У разных сборок таймаут называется timeout или stimeout. rw_timeout к
    RTSP-демультиплексору не относится: часть сборок отвечает «Option not found»
    и запись даже не начинается.
    """
    log_ffmpeg_version(ffmpeg)
    supported = rtsp_demuxer_options(ffmpeg)
    rejected = _REJECTED_OPTIONS.get(ffmpeg, set())
    args = ["-rtsp_transport", "tcp"]
    timeout = str(max(1, int(timeout_us)))
    if "timeout" in supported and "timeout" not in rejected:
        args += ["-timeout", timeout]
    elif "stimeout" in supported and "stimeout" not in rejected:
        args += ["-stimeout", timeout]
    elif not supported and "timeout" not in rejected:
        # Справка не прочиталась: у текущей сборки установщика таймаут называется timeout.
        args += ["-timeout", timeout]
    return args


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


def _resilient_input_args() -> list[str]:
    """Камеры иногда отдают пакеты без PTS и битые HEVC-кадры.

    Одного genpts мало: muxer matroska всё равно останавливает запись с
    «Can't write packet with unknown timestamp». Метки по системным часам
    и igndts дают непрерывные PTS, discardcorrupt пропускает битый кадр.
    """
    return [
        "-use_wallclock_as_timestamps",
        "1",
        "-fflags",
        "+genpts+igndts+discardcorrupt",
        "-err_detect",
        "ignore_err",
    ]


def _segment_container_args(container: str) -> list[str]:
    if container == "mp4":
        # Фрагментированный MP4 читается даже после обрыва процесса.
        return [
            "-segment_format",
            "mp4",
            "-segment_format_options",
            "movflags=+frag_keyframe+empty_moov+default_base_moof:flush_packets=1",
        ]
    # Matroska с частыми кластерами остаётся читаемой, если ffmpeg убили.
    return [
        "-segment_format",
        "matroska",
        "-segment_format_options",
        "flush_packets=1:cluster_time_limit=2000",
    ]


def build_record_command(
    ffmpeg: str,
    rtsp_url: str,
    output_pattern: str,
    segment_seconds: int,
    container: str = "mkv",
    audio_codec: str | None = None,
    audio_url: str = "",
) -> list[str]:
    container = "mp4" if container == "mp4" else "mkv"
    command = [
        ffmpeg,
        "-hide_banner",
        "-loglevel",
        "error",
    ]
    if str(rtsp_url).lower().startswith("rtsp://"):
        command += rtsp_input_args(ffmpeg)
        command += _resilient_input_args()
    elif not str(rtsp_url).lower().startswith(("http://", "https://")):
        command += ["-re", "-stream_loop", "-1"]
    from nvr.audio import audio_encode_args

    separate_audio = bool(audio_codec and audio_url and audio_url != rtsp_url)
    command += [
        "-i",
        rtsp_url,
    ]
    if separate_audio:
        if str(audio_url).lower().startswith("rtsp://"):
            command += rtsp_input_args(ffmpeg)
        command += ["-i", audio_url]
    command += [
        "-map",
        "0:v:0",
        "-c:v",
        "copy",
    ]
    command += audio_encode_args(audio_codec, 1 if separate_audio else 0)
    command += [
        "-avoid_negative_ts",
        "make_zero",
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
    command += _segment_container_args(container)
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
    audio_codec: str | None = None,
    audio_url: str = "",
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
        command += rtsp_input_args(ffmpeg)
        command += _resilient_input_args()
    elif not str(source_url).lower().startswith(("http://", "https://")):
        command += ["-re", "-stream_loop", "-1"]
    separate_audio = bool(audio_codec and audio_url and audio_url != source_url)
    command += [
        "-i",
        source_url,
    ]
    if separate_audio:
        if str(audio_url).lower().startswith("rtsp://"):
            command += rtsp_input_args(ffmpeg)
        command += ["-i", audio_url]
    command += [
        "-map",
        "0:v:0",
        "-vf",
        crop_filter(crop),
        *encoder_args(encoder),
    ]
    from nvr.audio import audio_encode_args

    command += audio_encode_args(audio_codec, 1 if separate_audio else 0)
    command += [
        "-avoid_negative_ts",
        "make_zero",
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
    command += _segment_container_args(container)
    command.append(output_pattern)
    return command
