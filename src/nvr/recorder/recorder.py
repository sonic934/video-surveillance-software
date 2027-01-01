"""Запись на диск: весь кадр без перекодирования или отдельные каналы."""

from __future__ import annotations

import logging
import subprocess
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from nvr.bootlog import redact_secrets
from nvr.archive.catalog import camera_dir
from nvr.archive.kinds import kind_for_mode, write_kind
import cv2

from nvr.detect.crossing import CrossingDetector
from nvr.detect.confirm import AlarmConfirmer, map_roi_detection, merge_detections, motion_mask, motion_roi, snapshot_score
from nvr.detect.objects import ObjectDetector, draw_detections
from nvr.detect.suppress import filter_suppressed
from nvr.detect.tracker import IouTracker
from nvr.journal import VisitEvent, append_visit, daily_counts, load_visits, save_visit_snapshot
from nvr.models import (
    RECORD_CHANNELS,
    Camera,
    CropRect,
    RecordingSettings,
    VirtualChannel,
    VisitLine,
    channel_detect_classes,
    channel_detect_enabled,
    channel_class_confidence,
    channel_detect_exclude,
    channel_detect_min_size,
    channel_detect_zones,
    channel_record_mode,
    channel_record_stream,
    channel_visit_enabled,
    channel_visit_line,
    channel_visit_zone,
    record_stream_url,
)
from nvr.events import append_event, make_event, save_event_snapshot
from nvr.notify import AlarmNotifier, NotifySettings
from nvr.recorder.ffmpeg_log import FfmpegStderrGate, is_decoder_join_noise
from nvr.recorder.ffmpeg import (
    build_channel_record_command,
    build_record_command,
    find_ffmpeg,
    rejected_rtsp_option,
    remember_rejected_rtsp_option,
    select_encode_ffmpeg,
)
from nvr.paths import app_data_dir
from nvr.power import ResumeDetector, prevent_sleep
from nvr.recorder.gaps import RecordingGap, append_gap, close_gap
from nvr.recorder.motion import MotionDetector
from nvr.recorder.storage import EMERGENCY_FREE_GB, cleanup_storage, free_gb
from nvr.recorder.watchdog import (
    HEALTH_ERROR,
    HEALTH_OFF,
    HEALTH_OK,
    HEALTH_STALLED,
    HEALTH_STARTING,
    OutputSnapshot,
    file_grew,
    is_stalled,
    newest_output,
)
from nvr.streams.crop import crop_frame

NO_OUTPUT_SECONDS = 8.0
DEFAULT_STALL_SECONDS = 20.0
from nvr.winjob import assign_child, stop_child
from nvr.winproc import hidden_kwargs

log = logging.getLogger(__name__)


def _audio_failed(text: str) -> bool:
    lowered = (text or "").lower()
    markers = (
        "audio",
        "aac",
        "pcm_alaw",
        "pcm_mulaw",
        "could not find codec",
        "error initializing output stream",
        "invalid audio",
    )
    return any(marker in lowered for marker in markers)


@dataclass
class RecordTarget:
    key: str
    camera_id: str
    channel_index: int | None
    name: str
    url: str
    crop: CropRect | None
    encode: bool
    mode: str
    kind: str = "continuous"


def plan_recordings(camera: Camera, settings: RecordingSettings) -> list[RecordTarget]:
    """Какие файлы должна писать камера при текущих настройках."""
    if not camera.enabled:
        return []
    if camera.records_per_channel():
        targets: list[RecordTarget] = []
        for channel in camera.channels():
            mode = channel_record_mode(camera, channel.index, settings.mode)
            if mode == "off":
                continue
            url = record_stream_url(camera, channel_record_stream(camera, channel.index))
            if not url:
                continue
            targets.append(
                RecordTarget(
                    key=f"{camera.id}:{channel.index}",
                    camera_id=camera.id,
                    channel_index=channel.index,
                    name=channel.name,
                    url=url,
                    crop=channel.crop,
                    encode=True,
                    mode=mode,
                    kind=kind_for_mode(
                        mode,
                        manual=settings.mode == "off" and camera.recording_mode not in ("", "inherit", "off"),
                    ),
                )
            )
        return targets
    mode = camera.recording_mode if camera.recording_mode and camera.recording_mode != "inherit" else settings.mode
    if mode == "off":
        return []
    url = camera.main_rtsp or camera.sub_rtsp
    if not url:
        return []
    return [
        RecordTarget(
            key=camera.id,
            camera_id=camera.id,
            channel_index=None,
            name=camera.name,
            url=url,
            crop=None,
            encode=False,
            mode=mode or "off",
            kind=kind_for_mode(
                mode or "off",
                manual=settings.mode == "off" and camera.recording_mode not in ("", "inherit", "off"),
            ),
        )
    ]


class RecordJob:
    def __init__(self, camera: Camera, settings: RecordingSettings, target: RecordTarget) -> None:
        self.camera = camera
        self.settings = settings
        self.target = target
        self.process: subprocess.Popen | None = None
        self.mode = target.mode
        self.motion_until = 0.0
        self.recording = False
        self.last_error = ""
        self._retry_after = 0.0
        self._backoff = 8.0
        self._started_at = 0.0
        self._want_recording = False
        self._pending_start = False
        self._stderr_thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self.detectors: dict[str, MotionDetector] = {}
        self.encoder = "libx264"
        self.encode_ffmpeg = ""
        self.objects: ObjectDetector | None = None
        self.notify_settings = NotifySettings()
        self.notifier = None
        self._detect_at: dict[str, float] = {}
        self._ffmpeg_exe = ""
        self._option_error = ""
        self._audio_disabled = False
        self._audio_codec: str | None = None
        self._audio_url = ""
        self._audio_searching = False
        self._audio_restart = False
        self._audio_checked_at = 0.0
        self.health = HEALTH_OFF
        self._output_day = ""
        self._started_mono = 0.0
        self._last_growth_mono = 0.0
        self._last_snapshot = OutputSnapshot(None, 0, 0.0)
        self._gap_open = False
        self._stall_notified = False
        self.trackers: dict[str, IouTracker] = {}
        self.crossings: dict[str, CrossingDetector] = {}
        self.confirmers: dict[str, AlarmConfirmer] = {}
        self._presence: dict[str, dict] = {}
        self._detect_prev: dict[str, object] = {}
        self._best_snap: dict[str, tuple[float, bytes, list]] = {}
        self.overlays: dict[str, list] = {}
        self._preroll: subprocess.Popen | None = None
        self._ensure_detectors()

    def _ensure_detectors(self) -> None:
        channels = self._motion_channels()
        for channel in channels:
            if channel.key not in self.detectors:
                self.detectors[channel.key] = MotionDetector(
                    threshold=self.settings.motion_threshold,
                    min_area=self.settings.motion_min_area,
                )

    def _motion_channels(self) -> list[VirtualChannel]:
        channels = self.camera.channels()
        if self.target.channel_index is None:
            return channels
        return [channel for channel in channels if channel.index == self.target.channel_index]

    def update(self, camera: Camera, settings: RecordingSettings, target: RecordTarget) -> subprocess.Popen | None:
        changed = (
            self.target.url != target.url
            or self.target.encode != target.encode
            or self.target.crop != target.crop
            or self.target.channel_index != target.channel_index
        )
        self.camera = camera
        self.settings = settings
        self.target = target
        self.mode = target.mode
        self.detectors.clear()
        self._ensure_detectors()
        if changed and self.recording:
            return self.request_stop()
        return None

    def storage_root(self) -> Path:
        return Path(self.settings.storage_path)

    def output_dir(self) -> Path:
        day = datetime.now().strftime("%Y-%m-%d")
        path = camera_dir(self.storage_root(), self.camera.id, self.camera.name) / day
        path.mkdir(parents=True, exist_ok=True)
        return path

    def start_continuous_if_needed(self) -> None:
        if self.mode in ("continuous", "both"):
            self._want_recording = True
            self.start()
        else:
            self._want_recording = False
            self._ensure_preroll()

    def start(self) -> None:
        with self._lock:
            if self.process and self.process.poll() is None:
                self.recording = True
                return
            self._stop_preroll()
            if time.time() < self._retry_after:
                return
            if free_gb(self.storage_root()) < EMERGENCY_FREE_GB:
                self.last_error = "Мало места на диске"
                self.health = HEALTH_ERROR
                self._open_gap(self.last_error)
                log.warning("Запись %s не запущена: свободно меньше %.0f ГБ", self.target.name, EMERGENCY_FREE_GB)
                return
            if not self.target.url:
                self.last_error = "Нет RTSP URL"
                return
            try:
                if self.target.encode:
                    ffmpeg, encoder = select_encode_ffmpeg()
                    self.encode_ffmpeg = ffmpeg
                    self.encoder = encoder
                else:
                    ffmpeg = find_ffmpeg()
            except FileNotFoundError as exc:
                self.last_error = str(exc)
                log.error("%s", exc)
                return
            self._ffmpeg_exe = ffmpeg
            self._option_error = ""
            audio_codec, audio_url = self._audio_for_record()
            directory = self.output_dir()
            self._output_day = directory.name
            ext = "mp4" if self.settings.container == "mp4" else "mkv"
            if self.target.channel_index is None:
                pattern = str(directory / f"{self.camera.id}_%Y%m%d_%H%M%S.{ext}")
                command = build_record_command(
                    ffmpeg,
                    self.target.url,
                    pattern,
                    segment_seconds=max(1, int(self.settings.segment_minutes) * 60),
                    container=self.settings.container,
                    audio_codec=audio_codec,
                    audio_url=audio_url,
                )
            else:
                pattern = str(directory / f"{self.camera.id}_ch{self.target.channel_index}_%Y%m%d_%H%M%S.{ext}")
                command = build_channel_record_command(
                    ffmpeg,
                    self.target.url,
                    pattern,
                    segment_seconds=max(1, int(self.settings.segment_minutes) * 60),
                    crop=self.target.crop or CropRect(),
                    encoder=self.encoder,
                    container=self.settings.container,
                    audio_codec=audio_codec,
                    audio_url=audio_url,
                )
            try:
                self.process = subprocess.Popen(
                    command,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE,
                    **hidden_kwargs(),
                )
                assign_child(self.process.pid)
                self.recording = True
                self._started_at = time.time()
                self._started_mono = time.monotonic()
                self._last_growth_mono = self._started_mono
                self._last_snapshot = OutputSnapshot(None, 0, 0.0)
                self.health = HEALTH_STARTING
                self.last_error = ""
                self._stderr_thread = threading.Thread(
                    target=self._drain_stderr,
                    args=(self.process,),
                    name=f"ffmpeg-log-{self.target.key}",
                    daemon=True,
                )
                self._stderr_thread.start()
                log.info("Запись %s: %s", self.target.name, redact_secrets(" ".join(command)))
            except OSError as exc:
                self.last_error = str(exc)
                self.recording = False
                log.exception("Не удалось запустить запись %s", self.target.name)

    def _preroll_dir(self) -> Path:
        safe = self.target.key.replace(":", "_")
        path = app_data_dir() / "preroll" / safe
        path.mkdir(parents=True, exist_ok=True)
        return path

    def _ensure_preroll(self) -> None:
        pre = int(getattr(self.settings, "motion_pre_seconds", 0) or 0)
        if self.mode != "motion" or pre <= 0 or self.recording:
            return
        if self._preroll is not None and self._preroll.poll() is None:
            return
        try:
            ffmpeg = find_ffmpeg() if not self.target.encode else select_encode_ffmpeg()[0]
        except FileNotFoundError:
            return
        directory = self._preroll_dir()
        ext = "mp4" if self.settings.container == "mp4" else "mkv"
        pattern = str(directory / f"pre_%Y%m%d_%H%M%S.{ext}")
        if self.target.encode:
            _ffmpeg, encoder = select_encode_ffmpeg()
            command = build_channel_record_command(
                ffmpeg,
                self.target.url,
                pattern,
                segment_seconds=5,
                crop=self.target.crop or CropRect(),
                encoder=encoder,
                container=self.settings.container,
                audio_codec=self._audio_for_record()[0],
                audio_url=self._audio_for_record()[1],
            )
        else:
            command = build_record_command(
                ffmpeg,
                self.target.url,
                pattern,
                5,
                self.settings.container,
                audio_codec=self._audio_for_record()[0],
                audio_url=self._audio_for_record()[1],
            )
        try:
            self._preroll = subprocess.Popen(
                command,
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                **hidden_kwargs(),
            )
            assign_child(self._preroll.pid)
        except OSError:
            self._preroll = None

    def _stop_preroll(self) -> None:
        proc = self._preroll
        self._preroll = None
        if proc is not None:
            stop_child(proc, wait_s=0.6)

    def _trim_preroll(self) -> None:
        pre = int(getattr(self.settings, "motion_pre_seconds", 0) or 0)
        folder = self._preroll_dir()
        cutoff = time.time() - max(8, pre + 6)
        for path in folder.glob("*"):
            if not path.is_file():
                continue
            try:
                if path.stat().st_mtime < cutoff:
                    path.unlink()
            except OSError:
                continue

    def _promote_preroll(self) -> None:
        pre = int(getattr(self.settings, "motion_pre_seconds", 0) or 0)
        if pre <= 0:
            return
        folder = self._preroll_dir()
        dest = self.output_dir()
        cutoff = time.time() - pre - 2
        for path in sorted(folder.glob("*")):
            if path.suffix.lower() not in {".mkv", ".mp4"}:
                continue
            try:
                if path.stat().st_mtime < cutoff or path.stat().st_size <= 0:
                    continue
            except OSError:
                continue
            target = dest / path.name.replace("pre_", f"{self.camera.id}_pre_")
            try:
                target.write_bytes(path.read_bytes())
            except OSError:
                log.warning("Не удалось сохранить предзапись %s", path)

    def request_stop(self) -> subprocess.Popen | None:
        self._want_recording = False
        self._pending_start = False
        self._stop_preroll()
        with self._lock:
            proc = self.process
            self.process = None
            self.recording = False
            if self.health != HEALTH_ERROR:
                self.health = HEALTH_OFF
        if proc is not None and proc.poll() is None and proc.stdin:
            try:
                proc.stdin.write(b"q\n")
                proc.stdin.flush()
            except OSError:
                pass
        return proc

    def stop(self, wait_s: float = 1.5) -> None:
        proc = self.request_stop()
        if proc is not None:
            stop_child(proc, wait_s=wait_s)

    def tag_new_files(self) -> None:
        root = camera_dir(self.storage_root(), self.camera.id, self.camera.name)
        if not root.exists():
            return
        for path in root.rglob("*"):
            if not path.is_file() or path.suffix.lower() not in {".mkv", ".mp4"}:
                continue
            if self.target.channel_index is None:
                if not path.name.startswith(self.camera.id + "_") or "_ch" in path.stem:
                    continue
            elif not path.name.startswith(f"{self.camera.id}_ch{self.target.channel_index}_"):
                continue
            write_kind(path, self.target.kind)

    def _audio_for_record(self) -> tuple[str | None, str]:
        """Видео стартует сразу. Звук подключается, когда фоновый поиск его найдёт."""
        if self._audio_disabled or not getattr(self.camera, "record_audio", True):
            return None, ""
        if self._audio_codec:
            return self._audio_codec, self._audio_url or self.target.url
        self._start_audio_search()
        return None, ""

    def _start_audio_search(self) -> None:
        if self._audio_searching:
            return
        if self._audio_checked_at and time.time() - self._audio_checked_at < 120:
            return
        self._audio_searching = True

        def _work() -> None:
            try:
                from nvr.audio import find_camera_audio

                info = find_camera_audio(self.camera, self.target.url)
                self.camera.audio_status = info.label()
                self._audio_checked_at = time.time()
                if info.present:
                    self._audio_codec = info.codec
                    self._audio_url = info.url or self.target.url
                    self.camera.audio_rtsp = self._audio_url
                    log.info("Запись %s: найден звук %s на %s", self.target.name, info.codec, redact_secrets(info.url or ""))
                    if self.process is not None and self.process.poll() is None:
                        self._audio_restart = True
                else:
                    log.info("Запись %s: %s", self.target.name, info.label())
            except Exception:
                log.exception("Поиск звука %s не удался", self.target.name)
            finally:
                self._audio_searching = False

        threading.Thread(target=_work, name=f"audio-search-{self.target.key}", daemon=True).start()

    def poll(self) -> None:
        with self._lock:
            proc = self.process
        if proc and proc.poll() is not None:
            thread = self._stderr_thread
            if thread is not None:
                thread.join(timeout=1.0)
            err = self.last_error or f"FFmpeg завершился с кодом {proc.returncode}"
            ran_for = time.time() - self._started_at if self._started_at else 0.0
            rejected = remember_rejected_rtsp_option(self._ffmpeg_exe, self._option_error or err)
            if rejected:
                self._backoff = 4.0
                retry_in = 0.2
            elif ran_for >= 8:
                # Поток уже писался: после обрыва камеры или ffmpeg поднимаем запись сразу.
                self._backoff = 4.0
                retry_in = 2.0
            else:
                self._backoff = min(20.0, max(4.0, self._backoff * 2))
                retry_in = self._backoff
            log.warning(
                "Запись %s остановилась через %.1f с, повтор через %.1f с: %s",
                self.target.name,
                ran_for,
                retry_in,
                err,
            )
            with self._lock:
                self.process = None
                self.recording = False
                self.health = HEALTH_ERROR
                self._retry_after = time.time() + retry_in
            self._open_gap(err)
            if self._audio_codec and ran_for < 8 and _audio_failed(err):
                log.warning("Запись %s: звук сорвался, дальше только видео", self.target.name)
                self._audio_disabled = True
                self._audio_codec = None
                self._retry_after = time.time() + 0.3
            if not rejected and self.target.encode and self.encoder != "libx264" and ran_for < 8:
                log.warning("Аппаратный кодировщик %s не удержал запись, дальше libx264", self.encoder)
                from nvr.recorder import ffmpeg as ffmpeg_mod

                ffmpeg_mod._ENCODER_CACHE["choice"] = (self.encode_ffmpeg or find_ffmpeg(), "libx264")
                self.encoder = "libx264"
                self._retry_after = time.time() + 1
        if self._audio_restart and self.process is not None and self.process.poll() is None:
            log.info("Запись %s: звук найден, перезапускаю сегмент уже со звуком", self.target.name)
            self._audio_restart = False
            self.stop()
            self._retry_after = time.time() + 0.2
        if (
            self._want_recording
            and self.mode in ("continuous", "both")
            and self.process is None
            and time.time() >= self._retry_after
        ):
            self.start()
        if (
            self.mode == "motion"
            and self.process is None
            and time.time() < self.motion_until
            and time.time() >= self._retry_after
        ):
            self.start()
        if self.mode in ("motion", "both") and self.recording and self.mode != "both":
            if time.time() > self.motion_until:
                self.stop()
                self._ensure_preroll()
        if self.mode == "motion" and not self.recording:
            self._ensure_preroll()
            self._trim_preroll()
        self._watch_output()
        self._restart_on_new_day()

    def current_output_path(self) -> Path | None:
        return self._last_snapshot.path

    def _matching_files(self) -> list[Path]:
        root = camera_dir(self.storage_root(), self.camera.id, self.camera.name)
        if not root.exists():
            return []
        found: list[Path] = []
        for path in root.rglob("*"):
            if not path.is_file() or path.suffix.lower() not in {".mkv", ".mp4"}:
                continue
            if self.target.channel_index is None:
                if not path.name.startswith(self.camera.id + "_") or "_ch" in path.stem:
                    continue
            elif not path.name.startswith(f"{self.camera.id}_ch{self.target.channel_index}_"):
                continue
            found.append(path)
        return found

    def _watch_output(self) -> None:
        """Если ffmpeg жив, но файл не растёт, запись считается зависшей."""
        with self._lock:
            proc = self.process
            started = self._started_at
        if proc is None or proc.poll() is not None or not started:
            return
        snapshot = newest_output(self._matching_files())
        now_mono = time.monotonic()
        if file_grew(self._last_snapshot, snapshot):
            self._last_snapshot = snapshot
            self._last_growth_mono = now_mono
            self.health = HEALTH_OK
            self.last_error = ""
            self._close_gap()
            return
        if snapshot.path is not None:
            self._last_snapshot = snapshot
        stall_seconds = float(getattr(self.settings, "stall_seconds", DEFAULT_STALL_SECONDS) or DEFAULT_STALL_SECONDS)
        grace = NO_OUTPUT_SECONDS if self._last_snapshot.path is None else stall_seconds
        if not is_stalled(
            started_mono=self._started_mono,
            last_growth_mono=self._last_growth_mono,
            now_mono=now_mono,
            stall_seconds=stall_seconds,
            grace_seconds=grace,
        ):
            if self.health == HEALTH_STARTING and snapshot.size > 0:
                self.health = HEALTH_OK
            return
        reason = "FFmpeg не создал файл записи" if self._last_snapshot.path is None else "Файл записи перестал расти"
        self.last_error = self.last_error or reason
        self.health = HEALTH_STALLED
        log.warning("Запись %s зависла: %s", self.target.name, self.last_error)
        self._open_gap(self.last_error)
        self.stop()
        self.health = HEALTH_STALLED
        self._retry_after = time.time() + 2.0
        if self.mode in ("continuous", "both"):
            self._want_recording = True

    def _restart_on_new_day(self) -> None:
        """После полуночи новый сегмент должен лечь в папку новой даты."""
        if not self.recording or not self._output_day:
            return
        today = datetime.now().strftime("%Y-%m-%d")
        if today == self._output_day:
            return
        log.info("Запись %s переходит в папку %s", self.target.name, today)
        want = self._want_recording or self.mode in ("continuous", "both") or (
            self.mode == "motion" and time.time() < self.motion_until
        )
        self.stop()
        if want:
            if self.mode in ("continuous", "both"):
                self._want_recording = True
            self._retry_after = 0.0
            self.start()

    def restart_after_resume(self, reason: str) -> None:
        if not (self._want_recording or self.recording or (self.mode == "motion" and time.time() < self.motion_until)):
            return
        log.warning("Запись %s перезапускается: %s", self.target.name, reason)
        self.last_error = reason
        self._open_gap(reason)
        want_continuous = self.mode in ("continuous", "both")
        motion_active = self.mode == "motion" and time.time() < self.motion_until
        self.stop()
        self._retry_after = 0.0
        if want_continuous:
            self._want_recording = True
            self.start()
        elif motion_active:
            self.start()

    def _open_gap(self, reason: str) -> None:
        if self._gap_open:
            return
        if self.mode == "off":
            return
        self._gap_open = True
        append_gap(
            RecordingGap(
                started_at=datetime.now().isoformat(timespec="seconds"),
                camera_id=self.camera.id,
                channel_key=self.target.key,
                channel_name=self.target.name,
                reason=reason or "запись остановилась",
            )
        )

    def _close_gap(self) -> None:
        if not self._gap_open:
            return
        self._gap_open = False
        close_gap(self.target.key)

    def _drain_stderr(self, proc: subprocess.Popen) -> None:
        stream = proc.stderr
        if stream is None:
            return
        gate = FfmpegStderrGate()
        try:
            for raw in iter(stream.readline, b""):
                line = redact_secrets(raw.decode("utf-8", errors="replace").strip())
                if not line:
                    continue
                if rejected_rtsp_option(line):
                    self._option_error = line
                if not is_decoder_join_noise(line):
                    # Предупреждения RPS бывают при старте до ключевого кадра и не значат, что запись встала.
                    self.last_error = line[-500:]
                for level, message in gate.feed(line, time.monotonic()):
                    log.log(logging.INFO if level == "info" else logging.WARNING, "FFmpeg %s: %s", self.target.name, message)
            for level, message in gate.flush():
                log.log(logging.INFO if level == "info" else logging.WARNING, "FFmpeg %s: %s", self.target.name, message)
        except Exception:
            log.debug("Чтение stderr FFmpeg %s прервано", self.target.name, exc_info=True)
        finally:
            try:
                stream.close()
            except Exception:
                pass

    def on_frame(self, frame) -> list[str]:
        """Детекция движения и, если включено, людей и транспорта."""
        fired: list[str] = []
        self._ensure_detectors()
        motion_keys: list[str] = []
        for channel in self._motion_channels():
            detector = self.detectors[channel.key]
            if detector.update(frame, channel.crop):
                motion_keys.append(channel.key)
        smart = bool(self.settings.smart_detect and self.objects is not None and self.objects.available)
        object_keys: list[str] = []
        if smart:
            # Ночью человек может идти медленно, и порог движения его пропускает.
            # Модель проверяет канал раз в секунду, а не только после всплеска движения.
            try:
                object_keys = self._detect_objects(frame, motion_keys, force=True)
            except Exception:
                log.exception("Детекция объектов %s не удалась", self.target.name)
        try:
            visit_keys = self._track_visits(frame, motion_keys)
        except Exception:
            log.exception("Журнал проходов %s не удался", self.target.name)
            visit_keys = []
        trigger = object_keys if smart else motion_keys
        if visit_keys:
            trigger = list(dict.fromkeys([*trigger, *visit_keys]))
        if self.mode in ("motion", "both") and trigger:
            self.motion_until = time.time() + max(3, int(self.settings.motion_post_seconds))
            if self.mode == "motion":
                self._promote_preroll()
                self.start()
        fired.extend(trigger if smart else motion_keys)
        if not smart:
            for key in motion_keys:
                channel = next((item for item in self._motion_channels() if item.key == key), None)
                if channel is not None:
                    event = save_event_snapshot(
                        make_event(self.camera.id, channel.key, channel.name, "motion"),
                        frame,
                        channel.crop,
                    )
                    append_event(event)
                    self._notify(frame, channel, "motion", 0.0)
        return fired

    def _detect_objects(self, frame, motion_keys: list[str], force: bool = False) -> list[str]:
        found: list[str] = []
        now = time.time()
        for channel in self._motion_channels():
            if not force and channel.key not in motion_keys:
                continue
            if not channel_detect_enabled(self.camera, channel.index):
                continue
            last = self._detect_at.get(channel.key, 0.0)
            if now - last < 1.0:
                if now < self.motion_until:
                    found.append(channel.key)
                continue
            self._detect_at[channel.key] = now
            classes = channel_detect_classes(self.camera, channel.index, self.settings)
            if not classes:
                continue
            person_confidence = channel_class_confidence(self.camera, channel.index, "person", self.settings)
            vehicle_confidence = channel_class_confidence(self.camera, channel.index, "vehicle", self.settings)
            confidence = min(person_confidence, vehicle_confidence)
            try:
                detections = self.objects.detect(
                    frame,
                    channel.crop,
                    confidence=confidence,
                    classes=classes,
                    zones=channel_detect_zones(self.camera, channel.index),
                    exclude=channel_detect_exclude(self.camera, channel.index),
                    min_size=channel_detect_min_size(self.camera, channel.index, self.settings),
                    include_low=True,
                    person_confidence=person_confidence,
                    vehicle_confidence=vehicle_confidence,
                )
            except Exception:
                log.exception("Детекция канала %s не удалась", channel.name)
                continue
            detections = filter_suppressed(channel.key, detections)
            region = crop_frame(frame, channel.crop)
            previous = self._detect_prev.get(channel.key)
            current, mask = motion_mask(previous, region)
            self._detect_prev[channel.key] = current
            if getattr(self.settings, "detect_roi", True) and float(getattr(self.objects, "last_infer_ms", 0.0) or 0.0) < 220:
                roi = motion_roi(mask)
                if roi is not None:
                    try:
                        zoomed = self.objects.detect(
                            region,
                            roi,
                            confidence=confidence,
                            classes=classes,
                            exclude=channel_detect_exclude(self.camera, channel.index),
                            min_size=channel_detect_min_size(self.camera, channel.index, self.settings),
                            include_low=True,
                            person_confidence=person_confidence,
                            vehicle_confidence=vehicle_confidence,
                        )
                        detections = merge_detections(detections, [map_roi_detection(item, roi) for item in zoomed])
                    except Exception:
                        log.exception("Повторная детекция области движения %s не удалась", channel.name)
            self.overlays[channel.key] = [
                (item.kind, item.confidence, item.x, item.y, item.w, item.h, 0) for item in detections if item.confidence >= 0.28
            ]
            confirmer = self.confirmers.setdefault(channel.key, AlarmConfirmer())
            tracks = confirmer.tracker.tracks
            confirmed = confirmer.update(channel.key, detections, mask, now)
            self._log_presence(channel, frame, confirmer)
            self.overlays[channel.key] = [
                (track.kind, track.detection.confidence, track.detection.x, track.detection.y, track.detection.w, track.detection.h, track.track_id)
                for track in confirmer.tracker.tracks
                if track.missed == 0
            ]
            del tracks
            for track, best in confirmed:
                score = snapshot_score(region, best)
                key = f"{channel.key}:{track.track_id}"
                previous_best = self._best_snap.get(key)
                if previous_best is None or score >= previous_best[0]:
                    drawn_now = draw_detections(region, [best])
                    ok, encoded = cv2.imencode(".jpg", drawn_now)
                    if ok:
                        self._best_snap[key] = (score, encoded.tobytes(), [best])
                        if len(self._best_snap) > 32:
                            for old in list(self._best_snap)[:-32]:
                                del self._best_snap[old]
            if not confirmed:
                continue
            _track, best = max(confirmed, key=lambda item: item[1].confidence)
            drawn = [item[1] for item in confirmed]
            append_event(
                save_event_snapshot(
                    make_event(
                        self.camera.id,
                        channel.key,
                        channel.name,
                        best.kind,
                        best.confidence,
                        (best.x, best.y, best.w, best.h),
                    ),
                    frame,
                    channel.crop,
                    drawn,
                )
            )
            self._notify(frame, channel, best.kind, best.confidence, drawn, str(_track.track_id), channel.key)
            found.append(channel.key)
        return found

    def _track_visits(self, frame, motion_keys: list[str]) -> list[str]:
        if not getattr(self.settings, "visit_journal", True):
            return []
        if self.objects is None or not self.objects.available:
            return []
        fired: list[str] = []
        now = time.time()
        for channel in self._motion_channels():
            if not channel_visit_enabled(self.camera, channel.index):
                continue
            line = channel_visit_line(self.camera, channel.index)
            zone = channel_visit_zone(self.camera, channel.index)
            if line is None and zone is None:
                continue
            # Линию прохода проверяем и без всплеска движения: ночью шаг человека слабый.
            try:
                detections = self.objects.detect(
                    frame,
                    channel.crop,
                    confidence=float(self.settings.detect_confidence),
                    classes={"person", "vehicle"},
                    exclude=channel_detect_exclude(self.camera, channel.index),
                    min_size=channel_detect_min_size(self.camera, channel.index, self.settings),
                )
            except Exception:
                log.exception("Трекинг канала %s не удался", channel.name)
                continue
            detections = filter_suppressed(channel.key, detections)
            tracker = self.trackers.setdefault(channel.key, IouTracker())
            crossing = self.crossings.setdefault(channel.key, CrossingDetector())
            tracks = tracker.update(detections)
            for item in crossing.update(tracks, line=line, zone=zone, now=now):
                track = next((entry for entry in tracks if entry.track_id == item.track_id), None)
                box = track.detection if track is not None else None
                event = save_visit_snapshot(
                    VisitEvent(
                        at=datetime.now().isoformat(timespec="seconds"),
                        camera_id=self.camera.id,
                        channel_key=channel.key,
                        channel_name=channel.name,
                        kind=item.kind,
                        direction=item.direction,
                        confidence=item.confidence,
                        track_id=item.track_id,
                        x=box.x if box is not None else 0.0,
                        y=box.y if box is not None else 0.0,
                        w=box.w if box is not None else 0.0,
                        h=box.h if box is not None else 0.0,
                    ),
                    frame,
                    channel.crop,
                    [box] if box is not None else None,
                )
                append_visit(event)
                self._notify_visit(event)
                fired.append(channel.key)
        return fired

    def _log_presence(self, channel, frame, confirmer: AlarmConfirmer) -> None:
        if not getattr(self.settings, "visit_journal", True):
            return
        now = datetime.now()
        live: set[str] = set()
        for track in confirmer.tracker.tracks:
            if track.missed:
                continue
            best = track.best or track.detection
            if track.hits < 2 and best.confidence < 0.60:
                continue
            key = f"{channel.key}:{track.track_id}"
            live.add(key)
            state = self._presence.get(key)
            if state is None:
                direction = "появился" if track.kind == "person" else "проехал"
                event = save_visit_snapshot(
                    VisitEvent(
                        at=now.isoformat(timespec="seconds"),
                        camera_id=self.camera.id,
                        channel_key=channel.key,
                        channel_name=channel.name,
                        kind=track.kind,
                        direction=direction,
                        confidence=best.confidence,
                        track_id=track.track_id,
                        x=best.x,
                        y=best.y,
                        w=best.w,
                        h=best.h,
                    ),
                    frame,
                    channel.crop,
                    [best],
                )
                append_visit(event)
                self._presence[key] = {"started": now, "channel": channel, "kind": track.kind, "best": best}
            else:
                state["last"] = now
                if best.confidence >= state["best"].confidence:
                    state["best"] = best
        prefix = channel.key + ":"
        for key, state in list(self._presence.items()):
            if not key.startswith(prefix) or key in live:
                continue
            started = state["started"]
            ended = state.get("last") or now
            best = state["best"]
            append_visit(
                save_visit_snapshot(
                    VisitEvent(
                        at=ended.isoformat(timespec="seconds"),
                        camera_id=self.camera.id,
                        channel_key=channel.key,
                        channel_name=state["channel"].name,
                        kind=state["kind"],
                        direction="ушёл",
                        confidence=best.confidence,
                        track_id=int(key.rsplit(":", 1)[-1]),
                        x=best.x,
                        y=best.y,
                        w=best.w,
                        h=best.h,
                        ended_at=ended.isoformat(timespec="seconds"),
                        duration_seconds=max(0.0, (ended - started).total_seconds()),
                    ),
                    frame,
                    channel.crop,
                    [best],
                )
            )
            del self._presence[key]

    def _notify_visit(self, event: VisitEvent) -> None:
        settings = self.notify_settings
        if self.notifier is None:
            return
        if not getattr(settings, "notify_visit", False):
            return
        if not (settings.telegram_enabled or settings.vk_enabled):
            return
        jpeg = None
        if event.snapshot:
            try:
                jpeg = Path(event.snapshot).read_bytes()
            except OSError:
                jpeg = None
        kind = "человек" if event.kind == "person" else "транспорт"
        text = f"{event.channel_name}: {kind} {event.direction}"
        self.notifier.send(settings, text, jpeg, confidence=event.confidence)

    def _notify(self, frame, channel, kind: str, confidence: float, detections=None, track_key: str = "", channel_key: str = "") -> None:
        settings = self.notify_settings
        if self.notifier is None or not self.notifier.allows(settings, self.camera.id, kind, track_key):
            return
        jpeg = None
        best = self._best_snap.get(f"{channel_key}:{track_key}") if channel_key and track_key else None
        if best is not None:
            jpeg = best[1]
        else:
            try:
                region = crop_frame(frame, channel.crop)
                if detections:
                    region = draw_detections(region, detections)
                ok, encoded = cv2.imencode(".jpg", region)
                if ok:
                    jpeg = encoded.tobytes()
            except Exception:
                jpeg = None
        label = {"person": "человек", "vehicle": "транспорт", "motion": "движение"}.get(kind, kind)
        text = f"{channel.name}: {label}, уверенность {confidence:.2f}"
        self.notifier.send(settings, text, jpeg, confidence=confidence)


class RecorderService:
    def __init__(self, settings: RecordingSettings) -> None:
        self.settings = settings
        self.jobs: dict[str, RecordJob] = {}
        self._jobs_lock = threading.RLock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.disk_blocked = False
        self.force_stop = False
        self._stopping_procs: list[tuple[float, subprocess.Popen]] = []
        self._wake = threading.Event()
        self.objects = ObjectDetector(
            model_name=getattr(settings, "detect_model", "yolov8n"),
            backend=getattr(settings, "detect_backend", "cpu"),
        )
        self.overlays: dict[str, list] = {}
        self.notify_settings = NotifySettings()
        self.notifier = AlarmNotifier()
        self._resume = ResumeDetector()
        self._alerted: dict[str, float] = {}
        self._sleep_guard = False
        self._summary_day = ""

    def reload_detector(self) -> None:
        self.objects = ObjectDetector(
            model_name=getattr(self.settings, "detect_model", "yolov8n"),
            backend=getattr(self.settings, "detect_backend", "cpu"),
        )

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self.notifier.bind_settings(self.notify_settings)
        self._thread = threading.Thread(target=self._loop, name="recorder-service", daemon=True)
        self._thread.start()

    def recording_errors(self) -> list[str]:
        errors: list[str] = []
        with self._jobs_lock:
            jobs = list(self.jobs.values())
        for job in jobs:
            if job.health == HEALTH_OK:
                continue
            if job.recording and job.health == HEALTH_STARTING:
                continue
            if not job.last_error and job.health not in (HEALTH_STALLED, HEALTH_ERROR):
                continue
            if job.mode in ("continuous", "both") and not job._want_recording:
                continue
            if job.mode == "motion" and time.time() >= job.motion_until and not job.recording:
                continue
            text = f"{job.target.name}: {job.last_error or job.health}"
            if text not in errors:
                errors.append(text)
        return errors

    def channel_health(self, camera_id: str, channel_index: int) -> str:
        with self._jobs_lock:
            channel_job = self.jobs.get(f"{camera_id}:{channel_index}")
            if channel_job is not None:
                return channel_job.health
            whole = self.jobs.get(camera_id)
            if whole is not None:
                return whole.health
        return HEALTH_OFF

    def health_summary(self) -> str:
        with self._jobs_lock:
            jobs = list(self.jobs.values())
        if not jobs:
            return "Запись выкл"
        states = [job.health for job in jobs]
        if any(state in (HEALTH_STALLED, HEALTH_ERROR) for state in states):
            return "Запись не идёт"
        if any(state == HEALTH_STARTING for state in states):
            return "Запись запускается"
        if any(state == HEALTH_OK for state in states):
            return "Запись идёт"
        return "Запись выкл"

    def active_output_paths(self) -> set[Path]:
        paths: set[Path] = set()
        with self._jobs_lock:
            jobs = list(self.jobs.values())
        for job in jobs:
            path = job.current_output_path()
            if path is not None:
                paths.add(path)
            for item in job._matching_files():
                try:
                    if time.time() - item.stat().st_mtime < 30:
                        paths.add(item)
                except OSError:
                    continue
        return paths

    def request_shutdown(self) -> list[subprocess.Popen]:
        self._stop.set()
        with self._jobs_lock:
            jobs = list(self.jobs.values())
        for job in jobs:
            self._remember_stopping(job.request_stop())
        return [proc for _started, proc in self._stopping_procs]

    def shutdown(self, wait_s: float = 1.5) -> None:
        procs = self.request_shutdown()
        self._stopping_procs = []
        deadline = time.time() + max(0.1, wait_s)
        for proc in procs:
            remain = max(0.05, deadline - time.time())
            stop_child(proc, wait_s=remain)
        if self._thread:
            self._thread.join(timeout=0.4)
        prevent_sleep(False)
        self._sleep_guard = False

    def _remember_stopping(self, proc: subprocess.Popen | None) -> None:
        if proc is None:
            return
        with self._jobs_lock:
            if any(existing is proc for _started, existing in self._stopping_procs):
                return
            self._stopping_procs.append((time.time(), proc))

    def _reap_stopping(self) -> None:
        with self._jobs_lock:
            pending = list(self._stopping_procs)
        remain: list[tuple[float, subprocess.Popen]] = []
        now = time.time()
        for started, proc in pending:
            if proc.poll() is not None:
                stop_child(proc, wait_s=0.05)
                continue
            if now - started >= 1.5:
                stop_child(proc, wait_s=0.2)
                continue
            remain.append((started, proc))
        with self._jobs_lock:
            known = {id(proc) for _started, proc in remain}
            extras = [item for item in self._stopping_procs if id(item[1]) not in known and item not in pending]
            self._stopping_procs = remain + extras

    def sync(self, cameras: list[Camera], settings: RecordingSettings) -> None:
        previous = (getattr(self.settings, "detect_model", "yolov8n"), getattr(self.settings, "detect_backend", "cpu"))
        self.settings = settings
        current = (getattr(settings, "detect_model", "yolov8n"), getattr(settings, "detect_backend", "cpu"))
        if current != previous:
            self.reload_detector()
        wanted: dict[str, tuple[Camera, RecordTarget]] = {}
        for camera in cameras:
            if not camera.enabled:
                continue
            for target in plan_recordings(camera, settings):
                wanted[target.key] = (camera, target)
        with self._jobs_lock:
            for key in list(self.jobs):
                if key not in wanted:
                    self._remember_stopping(self.jobs[key].request_stop())
                    del self.jobs[key]
            for key, (camera, target) in wanted.items():
                job = self.jobs.get(key)
                if job is None:
                    job = RecordJob(camera, settings, target)
                    self.jobs[key] = job
                else:
                    self._remember_stopping(job.update(camera, settings, target))
                if self.force_stop or self.disk_blocked or target.mode == "off":
                    self._remember_stopping(job.request_stop())
                elif target.mode in ("continuous", "both"):
                    job._want_recording = True
                else:
                    job._want_recording = False
        self.start()
        self._wake.set()

    def note_loud_sound(self, camera_id: str, channel) -> None:
        now = time.time()
        if now - getattr(self, "_loud_at", 0.0) < 20:
            return
        self._loud_at = now
        with self._jobs_lock:
            jobs = [job for job in self.jobs.values() if job.target.camera_id == camera_id]
        for job in jobs:
            job.motion_until = max(job.motion_until, now + max(3, int(self.settings.motion_post_seconds or 20)))
            job._want_recording = True
        try:
            from nvr.journal import VisitEvent, append_visit

            append_visit(
                VisitEvent(
                    at=datetime.now().isoformat(timespec="seconds"),
                    camera_id=camera_id,
                    channel_key=channel.key,
                    channel_name=channel.name,
                    kind="sound",
                    direction="громкий звук",
                )
            )
        except Exception:
            log.exception("Не удалось записать громкий звук в журнал")
        log.info("Громкий звук: %s", channel.name)

    def on_frame(self, camera_id: str, frame) -> list[str]:
        fired: list[str] = []
        with self._jobs_lock:
            jobs = [job for job in self.jobs.values() if job.target.camera_id == camera_id]
        for job in jobs:
            job.objects = self.objects
            job.settings = self.settings
            job.notify_settings = self.notify_settings
            job.notifier = self.notifier
            self.overlays.update(job.overlays)
            try:
                keys = job.on_frame(frame)
            except Exception:
                log.exception("Обработка кадра %s не удалась", job.target.name)
                continue
            for key in keys:
                if key not in fired:
                    fired.append(key)
        return fired

    def is_recording(self, camera_id: str) -> bool:
        with self._jobs_lock:
            return any(job.recording for job in self.jobs.values() if job.target.camera_id == camera_id)

    def channel_is_recording(self, camera_id: str, channel_index: int) -> bool:
        with self._jobs_lock:
            channel_job = self.jobs.get(f"{camera_id}:{channel_index}")
            if channel_job is not None:
                return channel_job.recording
            whole = self.jobs.get(camera_id)
            return bool(whole and whole.recording)

    def _loop(self) -> None:
        try:
            import sys

            if sys.platform == "win32":
                import ctypes

                ctypes.windll.kernel32.SetThreadPriority(ctypes.windll.kernel32.GetCurrentThread(), 0)
        except Exception:
            pass
        last_cleanup = time.time()
        while not self._stop.is_set():
            try:
                with self._jobs_lock:
                    jobs = list(self.jobs.values())
                self._reap_stopping()
                for job in jobs:
                    try:
                        job.poll()
                        job.tag_new_files()
                    except Exception:
                        log.exception("Ошибка обслуживания записи")
                self._handle_resume()
                self._update_sleep_guard()
                self._emit_health_alerts()
                self._maybe_daily_summary()
                now = time.time()
                if now - last_cleanup > 15:
                    last_cleanup = now
                    try:
                        self.enforce_storage()
                    except Exception:
                        log.exception("Ошибка очистки архива")
            except Exception:
                log.exception("Сбой потока записи")
            self._wake.wait(1.0)
            self._wake.clear()

    def enforce_storage(self) -> None:
        root = Path(self.settings.storage_path or ".")
        cleanup_storage(
            root,
            retention_days=self.settings.retention_days,
            max_archive_gb=self.settings.max_archive_gb,
            emergency_free_gb=EMERGENCY_FREE_GB,
            protected=self.active_output_paths(),
        )
        free = free_gb(root)
        if free < EMERGENCY_FREE_GB:
            if not self.disk_blocked:
                log.warning("Свободно %.2f ГБ, запись остановлена до освобождения места", free)
            self.disk_blocked = True
            with self._jobs_lock:
                jobs = list(self.jobs.values())
            for job in jobs:
                job.last_error = "Мало места на диске"
                job.health = HEALTH_ERROR
                job._open_gap(job.last_error)
                self._remember_stopping(job.request_stop())
            return
        if self.disk_blocked:
            log.info("Свободное место восстановлено, запись продолжается")
            self.disk_blocked = False
            with self._jobs_lock:
                jobs = list(self.jobs.values())
            for job in jobs:
                if job.mode != "off" and job.mode in ("continuous", "both"):
                    job._want_recording = True

    def _handle_resume(self) -> None:
        jump = self._resume.poll()
        if not jump:
            return
        reason = "компьютер вышел из сна" if jump > 0 else "системные часы переведены"
        log.warning("Обнаружен скачок времени %.1f с: %s", jump, reason)
        with self._jobs_lock:
            jobs = list(self.jobs.values())
        for job in jobs:
            try:
                job.restart_after_resume(reason)
            except Exception:
                log.exception("Не удалось перезапустить запись после пробуждения")

    def _update_sleep_guard(self) -> None:
        wanted = bool(getattr(self.settings, "prevent_sleep", True))
        with self._jobs_lock:
            recording = any(job.recording or job._want_recording for job in self.jobs.values())
        enable = wanted and recording and not self.force_stop
        if enable != self._sleep_guard:
            prevent_sleep(enable)
            self._sleep_guard = enable

    def _emit_health_alerts(self) -> None:
        alert_after = float(getattr(self.settings, "stall_alert_seconds", 30) or 30)
        settings = self.notify_settings
        if not getattr(settings, "notify_recording", True):
            return
        if not (settings.telegram_enabled or settings.vk_enabled):
            return
        now = time.time()
        with self._jobs_lock:
            jobs = list(self.jobs.values())
        for job in jobs:
            wanted = job._want_recording or (job.mode == "motion" and now < job.motion_until)
            if not wanted and job.health == HEALTH_OFF:
                continue
            key = job.target.key
            unhealthy = job.health in (HEALTH_STALLED, HEALTH_ERROR) or (
                wanted and not job.recording and job.health != HEALTH_STARTING
            )
            if unhealthy:
                started = self._alerted.get(key)
                if started is None:
                    self._alerted[key] = now
                    continue
                if now - started < alert_after:
                    continue
                if job._stall_notified:
                    continue
                text = f"Запись остановилась: {job.target.name}. {job.last_error or 'нет новых данных'}"
                self._send_health_alert(text)
                job._stall_notified = True
            elif job.health == HEALTH_OK and job._stall_notified:
                self._send_health_alert(f"Запись восстановлена: {job.target.name}")
                job._stall_notified = False
                self._alerted.pop(key, None)
            elif job.health == HEALTH_OK:
                self._alerted.pop(key, None)

    def _maybe_daily_summary(self) -> None:
        if not getattr(self.settings, "daily_summary", False) and not getattr(
            self.notify_settings, "notify_daily_summary", False
        ):
            return
        now = datetime.now()
        hour = int(getattr(self.settings, "daily_summary_hour", 21) or 21)
        day = now.strftime("%Y-%m-%d")
        if now.hour < hour or self._summary_day == day:
            return
        self._summary_day = day
        counts = daily_counts(load_visits())
        text = (
            f"Сводка за {day}: вошло {counts.get('вошёл', 0)}, вышло {counts.get('вышел', 0)}, "
            f"заехало {counts.get('заехал', 0)}, выехало {counts.get('выехал', 0)}."
        )
        snaps = [event for event in load_visits() if event.snapshot][-3:]
        jpeg = None
        if snaps:
            try:
                jpeg = Path(snaps[-1].snapshot).read_bytes()
            except OSError:
                jpeg = None
        self.notifier.send(self.notify_settings, text, jpeg)

    def _send_health_alert(self, text: str) -> None:
        settings = self.notify_settings
        self.notifier.send(settings, text, None)
