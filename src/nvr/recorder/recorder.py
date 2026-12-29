"""Запись на диск: весь кадр без перекодирования или отдельные каналы."""

from __future__ import annotations

import logging
import subprocess
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from nvr.archive.catalog import camera_dir
from nvr.archive.kinds import kind_for_mode, write_kind
import cv2

from nvr.detect.objects import ObjectDetector
from nvr.events import append_event, make_event, save_event_snapshot
from nvr.notify import AlarmNotifier, NotifySettings
from nvr.models import (
    RECORD_CHANNELS,
    Camera,
    CropRect,
    RecordingSettings,
    VirtualChannel,
    channel_detect_classes,
    channel_detect_enabled,
    channel_detect_zones,
    channel_record_mode,
    channel_record_stream,
    record_stream_url,
)
from nvr.recorder.ffmpeg import (
    build_channel_record_command,
    build_record_command,
    find_ffmpeg,
    rejected_rtsp_option,
    remember_rejected_rtsp_option,
    select_encode_ffmpeg,
)
from nvr.recorder.motion import MotionDetector
from nvr.recorder.storage import EMERGENCY_FREE_GB, cleanup_storage, free_gb
from nvr.streams.crop import crop_frame

NO_OUTPUT_SECONDS = 8.0
from nvr.winjob import assign_child, stop_child
from nvr.winproc import hidden_kwargs

log = logging.getLogger(__name__)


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
        self.notifier = AlarmNotifier()
        self._detect_at: dict[str, float] = {}
        self._ffmpeg_exe = ""
        self._option_error = ""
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

    def start(self) -> None:
        with self._lock:
            if self.process and self.process.poll() is None:
                self.recording = True
                return
            if time.time() < self._retry_after:
                return
            if free_gb(self.storage_root()) < EMERGENCY_FREE_GB:
                self.last_error = "Мало места на диске"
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
            directory = self.output_dir()
            ext = "mp4" if self.settings.container == "mp4" else "mkv"
            if self.target.channel_index is None:
                pattern = str(directory / f"{self.camera.id}_%Y%m%d_%H%M%S.{ext}")
                command = build_record_command(
                    ffmpeg,
                    self.target.url,
                    pattern,
                    segment_seconds=max(1, int(self.settings.segment_minutes) * 60),
                    container=self.settings.container,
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
                self.last_error = ""
                self._stderr_thread = threading.Thread(
                    target=self._drain_stderr,
                    args=(self.process,),
                    name=f"ffmpeg-log-{self.target.key}",
                    daemon=True,
                )
                self._stderr_thread.start()
                log.info("Запись %s: %s", self.target.name, " ".join(command))
            except OSError as exc:
                self.last_error = str(exc)
                self.recording = False
                log.exception("Не удалось запустить запись %s", self.target.name)

    def request_stop(self) -> subprocess.Popen | None:
        self._want_recording = False
        self._pending_start = False
        with self._lock:
            proc = self.process
            self.process = None
            self.recording = False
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
                self._backoff = 8.0
                retry_in = 0.2
            elif ran_for < 15:
                self._backoff = min(60.0, max(8.0, self._backoff * 2))
                retry_in = self._backoff
            else:
                self._backoff = 8.0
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
                self._retry_after = time.time() + retry_in
            if not rejected and self.target.encode and self.encoder != "libx264" and ran_for < 8:
                log.warning("Аппаратный кодировщик %s не удержал запись, дальше libx264", self.encoder)
                from nvr.recorder import ffmpeg as ffmpeg_mod

                ffmpeg_mod._ENCODER_CACHE["choice"] = (self.encode_ffmpeg or find_ffmpeg(), "libx264")
                self.encoder = "libx264"
                self._retry_after = time.time() + 1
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
        self._fail_if_silent()

    def _fail_if_silent(self) -> None:
        """Если ffmpeg жив, но файл так и не появился, запись считается сорванной."""
        with self._lock:
            proc = self.process
            started = self._started_at
        if proc is None or proc.poll() is not None or not started:
            return
        if time.time() - started < NO_OUTPUT_SECONDS:
            return
        if self._has_output_since(started):
            return
        self.last_error = self.last_error or "FFmpeg не создал файл записи"
        log.warning("Запись %s не пишет файл уже %.0f с: %s", self.target.name, NO_OUTPUT_SECONDS, self.last_error)
        self.stop()
        self._retry_after = time.time() + 2.0
        if self.mode in ("continuous", "both"):
            self._want_recording = True

    def _has_output_since(self, started: float) -> bool:
        root = camera_dir(self.storage_root(), self.camera.id, self.camera.name)
        if not root.exists():
            return False
        for path in root.rglob("*"):
            if not path.is_file() or path.suffix.lower() not in {".mkv", ".mp4"}:
                continue
            if self.target.channel_index is None:
                if not path.name.startswith(self.camera.id + "_") or "_ch" in path.stem:
                    continue
            elif not path.name.startswith(f"{self.camera.id}_ch{self.target.channel_index}_"):
                continue
            try:
                stat = path.stat()
            except OSError:
                continue
            if stat.st_size > 0 and stat.st_mtime >= started - 2:
                return True
        return False

    def _drain_stderr(self, proc: subprocess.Popen) -> None:
        stream = proc.stderr
        if stream is None:
            return
        try:
            for raw in iter(stream.readline, b""):
                line = raw.decode("utf-8", errors="replace").strip()
                if line:
                    self.last_error = line[-500:]
                    if rejected_rtsp_option(line):
                        self._option_error = line
                    log.warning("FFmpeg %s: %s", self.target.name, line)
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
        if smart and motion_keys:
            object_keys = self._detect_objects(frame, motion_keys)
        trigger = object_keys if smart else motion_keys
        if self.mode in ("motion", "both") and trigger:
            self.motion_until = time.time() + max(3, int(self.settings.motion_post_seconds))
            if self.mode == "motion":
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

    def _detect_objects(self, frame, motion_keys: list[str]) -> list[str]:
        found: list[str] = []
        now = time.time()
        for channel in self._motion_channels():
            if channel.key not in motion_keys:
                continue
            if not channel_detect_enabled(self.camera, channel.index):
                continue
            last = self._detect_at.get(channel.key, 0.0)
            if now - last < 0.8:
                if now < self.motion_until:
                    found.append(channel.key)
                continue
            self._detect_at[channel.key] = now
            classes = channel_detect_classes(self.camera, channel.index, self.settings)
            if not classes:
                continue
            detections = self.objects.detect(
                frame,
                channel.crop,
                confidence=float(self.settings.detect_confidence),
                classes=classes,
                zones=channel_detect_zones(self.camera, channel.index),
            )
            if not detections:
                continue
            best = max(detections, key=lambda item: item.confidence)
            append_event(
                save_event_snapshot(
                    make_event(self.camera.id, channel.key, channel.name, best.kind, best.confidence),
                    frame,
                    channel.crop,
                )
            )
            self._notify(frame, channel, best.kind, best.confidence)
            found.append(channel.key)
        return found

    def _notify(self, frame, channel, kind: str, confidence: float) -> None:
        settings = self.notify_settings
        if not self.notifier.allows(settings, self.camera.id, kind):
            return
        jpeg = None
        try:
            region = crop_frame(frame, channel.crop)
            ok, encoded = cv2.imencode(".jpg", region)
            if ok:
                jpeg = encoded.tobytes()
        except Exception:
            jpeg = None
        label = {"person": "человек", "vehicle": "транспорт", "motion": "движение"}.get(kind, kind)
        text = f"{channel.name}: {label}, уверенность {confidence:.2f}"
        threading.Thread(
            target=self.notifier.send,
            args=(settings, text, jpeg),
            name="alarm-notify",
            daemon=True,
        ).start()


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
        self.objects = ObjectDetector()
        self.notify_settings = NotifySettings()
        self.notifier = AlarmNotifier()

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="recorder-service", daemon=True)
        self._thread.start()

    def recording_errors(self) -> list[str]:
        errors: list[str] = []
        with self._jobs_lock:
            jobs = list(self.jobs.values())
        for job in jobs:
            if job.recording or not job.last_error:
                continue
            if job.mode in ("continuous", "both") and not job._want_recording:
                continue
            text = f"{job.target.name}: {job.last_error}"
            if text not in errors:
                errors.append(text)
        return errors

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
        self.settings = settings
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

    def on_frame(self, camera_id: str, frame) -> list[str]:
        fired: list[str] = []
        with self._jobs_lock:
            jobs = [job for job in self.jobs.values() if job.target.camera_id == camera_id]
        for job in jobs:
            job.objects = self.objects
            job.notify_settings = self.notify_settings
            job.notifier = self.notifier
            for key in job.on_frame(frame):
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
        )
        free = free_gb(root)
        if free < EMERGENCY_FREE_GB:
            if not self.disk_blocked:
                log.warning("Свободно %.2f ГБ, запись остановлена до освобождения места", free)
            self.disk_blocked = True
            with self._jobs_lock:
                jobs = list(self.jobs.values())
            for job in jobs:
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
