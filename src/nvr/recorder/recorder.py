"""Запись RTSP на диск сегментами через FFmpeg (remux без перекодирования)."""

from __future__ import annotations

import logging
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path

from nvr.archive.catalog import camera_dir
from nvr.models import Camera, RecordingSettings, VirtualChannel
from nvr.recorder.ffmpeg import build_record_command, find_ffmpeg
from nvr.recorder.motion import MotionDetector
from nvr.recorder.storage import EMERGENCY_FREE_GB, cleanup_storage, free_gb

log = logging.getLogger(__name__)


class CameraRecorder:
    def __init__(self, camera: Camera, settings: RecordingSettings) -> None:
        self.camera = camera
        self.settings = settings
        self.process: subprocess.Popen | None = None
        self.mode = self._effective_mode()
        self.motion_until = 0.0
        self.recording = False
        self.last_error = ""
        self._retry_after = 0.0
        self._lock = threading.Lock()
        self.detectors: dict[str, MotionDetector] = {}
        self._ensure_detectors()

    def _effective_mode(self) -> str:
        if self.camera.recording_mode and self.camera.recording_mode != "inherit":
            return self.camera.recording_mode
        return self.settings.mode

    def _ensure_detectors(self) -> None:
        for channel in self.camera.channels():
            if channel.key not in self.detectors:
                self.detectors[channel.key] = MotionDetector(
                    threshold=self.settings.motion_threshold,
                    min_area=self.settings.motion_min_area,
                )

    def update_settings(self, camera: Camera, settings: RecordingSettings) -> None:
        self.camera = camera
        self.settings = settings
        self.mode = self._effective_mode()
        self.detectors.clear()
        self._ensure_detectors()

    def storage_root(self) -> Path:
        return Path(self.settings.storage_path)

    def output_dir(self) -> Path:
        day = datetime.now().strftime("%Y-%m-%d")
        path = camera_dir(self.storage_root(), self.camera.id, self.camera.name) / day
        path.mkdir(parents=True, exist_ok=True)
        return path

    def start_continuous_if_needed(self) -> None:
        if self.mode in ("continuous", "both"):
            self.start()

    def start(self) -> None:
        with self._lock:
            if self.process and self.process.poll() is None:
                self.recording = True
                return
            if time.time() < self._retry_after:
                return
            if free_gb(self.storage_root()) < EMERGENCY_FREE_GB:
                self.last_error = "Мало места на диске"
                log.warning("Запись %s не запущена: свободно меньше %.0f ГБ", self.camera.name, EMERGENCY_FREE_GB)
                return
            url = self.camera.main_rtsp or self.camera.sub_rtsp
            if not url:
                self.last_error = "Нет RTSP URL"
                return
            try:
                ffmpeg = find_ffmpeg()
            except FileNotFoundError as exc:
                self.last_error = str(exc)
                log.error("%s", exc)
                return
            directory = self.output_dir()
            ext = "mp4" if self.settings.container == "mp4" else "mkv"
            pattern = str(directory / f"{self.camera.id}_%Y%m%d_%H%M%S.{ext}")
            command = build_record_command(
                ffmpeg,
                url,
                pattern,
                segment_seconds=max(1, int(self.settings.segment_minutes) * 60),
                container=self.settings.container,
            )
            try:
                self.process = subprocess.Popen(
                    command,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE,
                )
                self.recording = True
                self.last_error = ""
                log.info("Запись %s: %s", self.camera.name, " ".join(command))
            except OSError as exc:
                self.last_error = str(exc)
                self.recording = False
                log.exception("Не удалось запустить запись %s", self.camera.name)

    def stop(self) -> None:
        with self._lock:
            proc = self.process
            self.process = None
            self.recording = False
        if not proc:
            return
        try:
            proc.terminate()
            try:
                proc.wait(timeout=4)
            except subprocess.TimeoutExpired:
                proc.kill()
        except OSError:
            log.exception("Ошибка остановки записи %s", self.camera.name)

    def poll(self) -> None:
        with self._lock:
            proc = self.process
        if proc and proc.poll() is not None:
            err = ""
            try:
                err = (proc.stderr.read() or b"").decode("utf-8", errors="replace")[-500:]
            except Exception:
                pass
            self.last_error = err or f"FFmpeg завершился с кодом {proc.returncode}"
            log.warning("Запись %s остановилась: %s", self.camera.name, self.last_error)
            with self._lock:
                self.process = None
                self.recording = False
                self._retry_after = time.time() + 8.0
            if self.mode in ("continuous", "both"):
                self.start()
        if self.mode in ("motion", "both") and self.recording and self.mode != "both":
            if time.time() > self.motion_until:
                self.stop()

    def on_frame(self, frame) -> list[str]:
        """Обрабатывает кадр целиком, детекция — по каждому виртуальному каналу."""
        fired: list[str] = []
        self._ensure_detectors()
        if self.mode not in ("motion", "both"):
            return fired
        channels: list[VirtualChannel] = self.camera.channels()
        for channel in channels:
            detector = self.detectors[channel.key]
            if detector.update(frame, channel.crop):
                fired.append(channel.key)
        if fired:
            self.motion_until = time.time() + max(3, int(self.settings.motion_post_seconds))
            if self.mode == "motion":
                self.start()
        return fired


class RecorderService:
    def __init__(self, settings: RecordingSettings) -> None:
        self.settings = settings
        self.recorders: dict[str, CameraRecorder] = {}
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.disk_blocked = False

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="recorder-service", daemon=True)
        self._thread.start()

    def shutdown(self) -> None:
        self._stop.set()
        for recorder in list(self.recorders.values()):
            recorder.stop()
        if self._thread:
            self._thread.join(timeout=3)

    def sync(self, cameras: list[Camera], settings: RecordingSettings) -> None:
        self.settings = settings
        wanted = {c.id: c for c in cameras if c.enabled}
        for camera_id in list(self.recorders):
            if camera_id not in wanted:
                self.recorders[camera_id].stop()
                del self.recorders[camera_id]
        for camera in wanted.values():
            recorder = self.recorders.get(camera.id)
            if recorder is None:
                recorder = CameraRecorder(camera, settings)
                self.recorders[camera.id] = recorder
            else:
                recorder.update_settings(camera, settings)
            if recorder.mode == "off" or self.disk_blocked:
                recorder.stop()
            else:
                recorder.start_continuous_if_needed()

    def on_frame(self, camera_id: str, frame) -> list[str]:
        recorder = self.recorders.get(camera_id)
        if not recorder:
            return []
        return recorder.on_frame(frame)

    def is_recording(self, camera_id: str) -> bool:
        recorder = self.recorders.get(camera_id)
        return bool(recorder and recorder.recording)

    def _loop(self) -> None:
        last_cleanup = 0.0
        while not self._stop.is_set():
            for recorder in list(self.recorders.values()):
                try:
                    recorder.poll()
                except Exception:
                    log.exception("Ошибка обслуживания записи")
            now = time.time()
            if now - last_cleanup > 15:
                last_cleanup = now
                try:
                    self.enforce_storage()
                except Exception:
                    log.exception("Ошибка очистки архива")
            self._stop.wait(1.0)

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
            for recorder in list(self.recorders.values()):
                recorder.stop()
            return
        if self.disk_blocked:
            log.info("Свободное место восстановлено, запись продолжается")
            self.disk_blocked = False
            for recorder in list(self.recorders.values()):
                if recorder.mode != "off":
                    recorder.start_continuous_if_needed()
