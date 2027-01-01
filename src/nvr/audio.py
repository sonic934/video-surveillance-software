"""Звук камеры: проверка потока, запись и воспроизведение."""

from __future__ import annotations

import logging
import re
import subprocess
import threading
import time
from dataclasses import dataclass

from nvr.recorder.ffmpeg import find_ffmpeg, rtsp_input_args
from nvr.winproc import hidden_kwargs

log = logging.getLogger(__name__)

_AUDIO_LINE = re.compile(r"Audio:\s*([A-Za-z0-9_]+)", re.IGNORECASE)
_PROBE_CACHE: dict[str, tuple[float, "AudioInfo"]] = {}
_PROBE_LOCK = threading.Lock()
COPY_CODECS = {"aac"}
TRANSCODE_CODECS = {"pcm_alaw", "pcm_mulaw", "pcm_s16le", "mp2", "mp3", "opus", "ac3"}


@dataclass
class AudioInfo:
    present: bool
    codec: str = ""
    detail: str = ""
    url: str = ""
    timed_out: bool = False
    can_add_onvif: bool = False
    native_audio_port: bool = False
    profile_token: str = ""
    encoder_token: str = ""
    source_token: str = ""

    def label(self) -> str:
        if self.timed_out:
            return "Проверка звука не успела, повтор будет позже"
        if not self.present:
            if self.can_add_onvif:
                return "В профиле нет звука, его можно добавить через ONVIF"
            if self.native_audio_port:
                return (
                    "В RTSP и ONVIF этой камеры звука нет. "
                    "Приложение V380 слышит микрофон по своему протоколу на порту 8800, "
                    "а поток /live/ch00_0 и /live/ch00_1 звук не отдаёт. "
                    "Пункт «Record audio» в клиенте V380 относится к записи на карту памяти и RTSP не включает."
                )
            return "В потоке нет звука"
        if self.codec in COPY_CODECS:
            return f"Звук есть: {self.codec.upper()}, пишется без перекодирования"
        if self.codec:
            return f"Звук есть: {self.codec}, в архив пишется AAC"
        return "Звук есть"


def probe_audio(url: str, timeout: float = 12.0, cache_seconds: float = 60.0) -> AudioInfo:
    """Смотрит RTSP или файл через ffmpeg. Таймаут не считается отсутствием звука."""
    if not url:
        return AudioInfo(False, detail="нет адреса потока")
    now = time.time()
    with _PROBE_LOCK:
        cached = _PROBE_CACHE.get(url)
        ttl = 15.0 if cached and cached[1].timed_out else cache_seconds
        if cached and now - cached[0] < ttl:
            return cached[1]
    info = _probe_now(url, timeout)
    log.info("Проверка звука %s: %s", _safe_url(url), info.label() if info.present or info.timed_out else (info.detail or info.label()))
    with _PROBE_LOCK:
        _PROBE_CACHE[url] = (now, info)
    return info


def clear_audio_cache(url: str = "") -> None:
    with _PROBE_LOCK:
        if url:
            _PROBE_CACHE.pop(url, None)
        else:
            _PROBE_CACHE.clear()


def _probe_now(url: str, timeout: float) -> AudioInfo:
    try:
        ffmpeg = find_ffmpeg()
    except FileNotFoundError:
        return AudioInfo(False, detail="FFmpeg не найден", url=url)
    command = [ffmpeg, "-hide_banner", "-analyzeduration", "5000000", "-probesize", "5000000"]
    if str(url).lower().startswith("rtsp://"):
        command += rtsp_input_args(ffmpeg)
    command += ["-i", url, "-t", "2.5", "-vn", "-f", "null", "-"]
    try:
        result = subprocess.run(
            command,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=timeout,
            **hidden_kwargs(),
        )
    except subprocess.TimeoutExpired:
        return AudioInfo(False, detail="таймаут проверки", url=url, timed_out=True)
    except OSError as exc:
        return AudioInfo(False, detail=str(exc), url=url, timed_out=True)
    text = (result.stderr or b"").decode("utf-8", errors="replace")
    match = _AUDIO_LINE.search(text)
    if not match:
        snippet = " ".join(line.strip() for line in text.splitlines() if "Audio" in line or "Stream #" in line)[:240]
        return AudioInfo(False, detail=snippet or "в потоке нет звуковой дорожки", url=url)
    codec = match.group(1).lower()
    return AudioInfo(True, codec=codec, detail=codec, url=url)


def audio_url_variants(camera) -> list[str]:
    """Адреса, на которых V380 и похожие камеры иногда отдают звук."""
    urls: list[str] = []
    for item in (
        getattr(camera, "audio_rtsp", ""),
        getattr(camera, "sub_rtsp", "") if getattr(camera, "audio_from_sub", False) else "",
        getattr(camera, "main_rtsp", ""),
        getattr(camera, "sub_rtsp", ""),
    ):
        if item:
            urls.append(item)
    host = getattr(camera, "host", "") or ""
    user = getattr(camera, "username", "") or ""
    password = getattr(camera, "password", "") or ""
    auth = ""
    if user:
        from urllib.parse import quote

        auth = f"{quote(user, safe='')}:{quote(password, safe='')}@"
    if host:
        paths = (
            "/live/ch00_0",
            "/live/ch00_1",
            "/live/ch01_0",
            "/live/ch01_1",
            "/live/av0_0",
            "/live/av0_1",
            "/live/av0",
            "/tcp/av0_0",
            "/tcp/av0_1",
            "/ch0_0.264",
            "/ch0_1.264",
            "/ch1/main/av_stream",
            "/ch1/sub/av_stream",
            "/onvif1",
            "/onvif2",
            "/11",
            "/12",
            "/stream1",
            "/stream2",
            f"/user={user}&password={password}&channel=1&stream=0.sdp",
            f"/user={user}&password={password}&channel=1&stream=1.sdp",
        )
        for path in paths:
            urls.append(f"rtsp://{auth}{host}:554{path}")
            urls.append(f"rtsp://{auth}{host}{path}")
    expanded: list[str] = []
    for url in urls:
        expanded.append(url)
        if "?" not in url:
            expanded.append(url + "?audio=1")
    seen: set[str] = set()
    unique: list[str] = []
    for url in expanded:
        if url and url not in seen:
            seen.add(url)
            unique.append(url)
    return unique


def find_camera_audio(camera, video_url: str = "") -> AudioInfo:
    """Ищет звук в профилях ONVIF и в типичных RTSP-адресах. Пишет результат каждой проверки."""
    urls = audio_url_variants(camera)
    onvif_note = ""
    can_add = False
    profile_token = ""
    encoder_token = ""
    source_token = ""
    if getattr(camera, "host", "") and camera.host != "demo":
        try:
            from nvr.onvif.client import OnvifClient

            client = OnvifClient(
                camera.host,
                camera.port,
                camera.username,
                camera.password,
                camera.onvif_path,
                timeout=(2.0, 4.0),
            )
            client.connect()
            client.get_audio_sources()
            encoders = client.get_audio_encoder_configurations()
            profiles = client.get_profiles()
            for profile in profiles:
                try:
                    profile.stream_uri = client.get_stream_uri(profile.token)
                except Exception as exc:
                    log.info("Поиск звука: профиль %s без URI: %s", profile.token, exc)
                    continue
                log.info(
                    "Поиск звука: профиль %s audio=%s source=%s uri=%s",
                    profile.token,
                    profile.audio_encoding or "нет",
                    profile.audio_source or "нет",
                    _safe_url(profile.stream_uri),
                )
                if profile.stream_uri:
                    urls.insert(0, profile.stream_uri)
                if not profile.audio_encoder_token:
                    compatible_enc, compatible_src = client.compatible_audio_tokens(profile.token)
                    if compatible_enc or compatible_src or encoders:
                        can_add = True
                        profile_token = profile.token
                        encoder_token = (compatible_enc or [item[0] for item in encoders] or [""])[0]
                        source_token = (compatible_src or [""])[0]
                        onvif_note = f"профиль {profile.token} без звука, можно добавить"
        except Exception as exc:
            log.info("Поиск звука: ONVIF недоступен: %s", exc)
    seen: set[str] = set()
    timed_out = False
    for url in urls:
        if not url or url in seen:
            continue
        seen.add(url)
        info = probe_audio(url, timeout=12.0, cache_seconds=300.0)
        log.info(
            "Поиск звука %s: %s -> %s",
            getattr(camera, "name", "") or getattr(camera, "host", ""),
            _safe_url(url),
            info.codec or info.detail or info.label(),
        )
        if info.present:
            info.url = url
            return info
        timed_out = timed_out or info.timed_out
    if timed_out:
        return AudioInfo(False, detail="таймаут проверки", timed_out=True)
    native_port = _tcp_open(getattr(camera, "host", ""), 8800)
    if native_port:
        log.info(
            "Поиск звука: порт 8800 открыт. У прошивок V380/Anyka EV3L звук приложения идёт туда, а RTSP часто остаётся без дорожки."
        )
    result = AudioInfo(
        False,
        detail=onvif_note or "в потоке нет звуковой дорожки",
        can_add_onvif=can_add,
        native_audio_port=native_port,
    )
    result.profile_token = profile_token
    result.encoder_token = encoder_token
    result.source_token = source_token
    if video_url:
        log.info("Поиск звука: у видео %s отдельный звук не найден", _safe_url(video_url))
    return result


def add_onvif_audio(camera, profile_token: str, encoder_token: str, source_token: str) -> None:
    from nvr.onvif.client import OnvifClient

    client = OnvifClient(camera.host, camera.port, camera.username, camera.password, camera.onvif_path, timeout=(2.0, 4.0))
    client.connect()
    client.add_audio_to_profile(profile_token, encoder_token, source_token)
    clear_audio_cache()


def _tcp_open(host: str, port: int, timeout: float = 1.5) -> bool:
    if not host or host == "demo":
        return False
    import socket

    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _safe_url(url: str) -> str:
    from nvr.bootlog import redact_secrets

    return redact_secrets(url or "")


def audio_encode_args(codec: str | None, input_index: int = 0) -> list[str]:
    """AAC копируется, G.711 и прочие дорожки перекодируются в AAC."""
    if not codec:
        return ["-an"]
    args = ["-map", f"{int(input_index)}:a:0"]
    if codec in COPY_CODECS:
        args += ["-c:a", "copy"]
    else:
        args += ["-c:a", "aac", "-b:a", "64k", "-ac", "1", "-ar", "16000"]
    return args


def pcm_level_db(samples) -> float:
    import numpy as np

    data = np.asarray(samples, dtype=np.float32)
    if data.size == 0:
        return -120.0
    rms = float(np.sqrt(np.mean(np.square(data))))
    if rms <= 1e-9:
        return -120.0
    return 20.0 * float(np.log10(min(1.0, rms)))


class PcmOutput:
    """Вывод PCM 16 кГц моно через Windows waveOut. На других системах молчит."""

    def __init__(self) -> None:
        self.volume = 0.8
        self.muted = False
        self._handle = None
        self._lock = threading.Lock()

    def write(self, pcm: bytes) -> None:
        if self.muted or not pcm or self.volume <= 0:
            return
        if not _winmm_available():
            return
        scaled = _scale_pcm(pcm, self.volume)
        with self._lock:
            _wave_write(self, scaled)

    def close(self) -> None:
        with self._lock:
            _wave_close(self)


class StreamAudio:
    """Читает звук RTSP или файла в фоне и отдаёт уровень."""

    def __init__(self, url: str, output: PcmOutput | None = None) -> None:
        self.url = url
        self.output = output or PcmOutput()
        self.level_db = -120.0
        self.error = ""
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._offset = 0.0

    def start(self, offset: float = 0.0) -> None:
        self.stop()
        self._stop.clear()
        self._offset = max(0.0, offset)
        self._thread = threading.Thread(target=self._run, name="audio-play", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=0.6)
        self._thread = None
        self.output.close()

    def _run(self) -> None:
        try:
            import av
        except Exception as exc:
            self.error = str(exc)
            return
        container = None
        try:
            options = {"rtsp_transport": "tcp", "stimeout": "2000000"} if self.url.lower().startswith("rtsp://") else {}
            container = av.open(self.url, options=options, timeout=(3.0, 2.0))
            stream = next((item for item in container.streams if item.type == "audio"), None)
            if stream is None:
                self.error = "в потоке нет звука"
                return
            if self._offset > 0 and not self.url.lower().startswith("rtsp://"):
                container.seek(int(self._offset * av.time_base))
            resampler = av.audio.resampler.AudioResampler(format="s16", layout="mono", rate=16000)
            for frame in container.decode(stream):
                if self._stop.is_set():
                    break
                for converted in resampler.resample(frame):
                    array = converted.to_ndarray()
                    self.level_db = pcm_level_db(array.astype("float32") / 32768.0)
                    self.output.write(array.tobytes())
        except Exception as exc:
            self.error = str(exc)
            log.info("Звук %s недоступен: %s", _safe_url(self.url), exc)
        finally:
            if container is not None:
                try:
                    container.close()
                except Exception:
                    pass
            self.output.close()


def _winmm_available() -> bool:
    import sys

    return sys.platform == "win32"


def _scale_pcm(pcm: bytes, volume: float) -> bytes:
    import numpy as np

    samples = np.frombuffer(pcm, dtype=np.int16).astype(np.float32)
    samples *= max(0.0, min(1.0, volume))
    return samples.astype(np.int16).tobytes()


def _wave_write(player: PcmOutput, pcm: bytes) -> None:
    import ctypes

    winmm = ctypes.windll.winmm
    if player._handle is None:
        class WAVEFORMATEX(ctypes.Structure):
            _fields_ = [
                ("wFormatTag", ctypes.c_ushort),
                ("nChannels", ctypes.c_ushort),
                ("nSamplesPerSec", ctypes.c_uint),
                ("nAvgBytesPerSec", ctypes.c_uint),
                ("nBlockAlign", ctypes.c_ushort),
                ("wBitsPerSample", ctypes.c_ushort),
                ("cbSize", ctypes.c_ushort),
            ]

        fmt = WAVEFORMATEX(1, 1, 16000, 32000, 2, 16, 0)
        handle = ctypes.c_void_p()
        if winmm.waveOutOpen(ctypes.byref(handle), 0xFFFFFFFF, ctypes.byref(fmt), 0, 0, 0) != 0:
            return
        player._handle = handle
    header = _WaveHeader(pcm)
    winmm.waveOutPrepareHeader(player._handle, ctypes.byref(header.hdr), ctypes.sizeof(header.hdr))
    winmm.waveOutWrite(player._handle, ctypes.byref(header.hdr), ctypes.sizeof(header.hdr))
    player._pending = getattr(player, "_pending", [])
    player._pending.append(header)
    player._pending = player._pending[-8:]


def _wave_close(player: PcmOutput) -> None:
    if player._handle is None:
        return
    import ctypes

    ctypes.windll.winmm.waveOutReset(player._handle)
    ctypes.windll.winmm.waveOutClose(player._handle)
    player._handle = None


class _WaveHeader:
    def __init__(self, pcm: bytes) -> None:
        import ctypes

        class WAVEHDR(ctypes.Structure):
            _fields_ = [
                ("lpData", ctypes.c_void_p),
                ("dwBufferLength", ctypes.c_uint),
                ("dwBytesRecorded", ctypes.c_uint),
                ("dwUser", ctypes.c_void_p),
                ("dwFlags", ctypes.c_uint),
                ("dwLoops", ctypes.c_uint),
                ("lpNext", ctypes.c_void_p),
                ("reserved", ctypes.c_void_p),
            ]

        self.buffer = ctypes.create_string_buffer(pcm)
        self.hdr = WAVEHDR(ctypes.cast(self.buffer, ctypes.c_void_p), len(pcm), 0, None, 0, 0, None, None)
