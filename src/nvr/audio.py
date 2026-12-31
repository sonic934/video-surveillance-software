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

    def label(self) -> str:
        if not self.present:
            return "В потоке нет звука"
        if self.codec in COPY_CODECS:
            return f"Звук есть: {self.codec.upper()}, пишется без перекодирования"
        if self.codec:
            return f"Звук есть: {self.codec}, в архив пишется AAC"
        return "Звук есть"


def probe_audio(url: str, timeout: float = 6.0) -> AudioInfo:
    """Смотрит RTSP или файл через ffmpeg. ffprobe в установщик не входит."""
    if not url:
        return AudioInfo(False, detail="нет адреса потока")
    now = time.time()
    with _PROBE_LOCK:
        cached = _PROBE_CACHE.get(url)
        if cached and now - cached[0] < 60:
            return cached[1]
    info = _probe_now(url, timeout)
    with _PROBE_LOCK:
        _PROBE_CACHE[url] = (now, info)
    return info


def _probe_now(url: str, timeout: float) -> AudioInfo:
    try:
        ffmpeg = find_ffmpeg()
    except FileNotFoundError:
        return AudioInfo(False, detail="FFmpeg не найден")
    command = [ffmpeg, "-hide_banner"]
    if str(url).lower().startswith("rtsp://"):
        command += rtsp_input_args(ffmpeg)
    command += ["-i", url, "-t", "0.4", "-vn", "-f", "null", "-"]
    try:
        result = subprocess.run(
            command,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=timeout,
            **hidden_kwargs(),
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return AudioInfo(False, detail=str(exc))
    text = (result.stderr or b"").decode("utf-8", errors="replace")
    match = _AUDIO_LINE.search(text)
    if not match:
        return AudioInfo(False, detail="в потоке нет звуковой дорожки")
    codec = match.group(1).lower()
    return AudioInfo(True, codec=codec, detail=codec)


def audio_encode_args(codec: str | None) -> list[str]:
    """AAC копируется, G.711 и прочие дорожки перекодируются в AAC."""
    if not codec:
        return ["-an"]
    args = ["-map", "0:a:0"]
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
            log.info("Звук %s недоступен: %s", self.url, exc)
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
