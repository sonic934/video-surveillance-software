"""Модели данных камер, профилей и настроек."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any
from uuid import uuid4

SPLIT_NONE = "none"
SPLIT_TOP_BOTTOM = "top_bottom"
SPLIT_LEFT_RIGHT = "left_right"
SPLIT_CUSTOM = "custom"
SPLIT_MODES = (SPLIT_NONE, SPLIT_TOP_BOTTOM, SPLIT_LEFT_RIGHT, SPLIT_CUSTOM)

STREAM_AUTO = "auto"
STREAM_MAIN = "main"
STREAM_SUB = "sub"
STREAM_CHOICES = (STREAM_AUTO, STREAM_MAIN, STREAM_SUB)

RECORD_WHOLE = "whole"
RECORD_CHANNELS = "channels"
RECORD_LAYOUTS = (RECORD_WHOLE, RECORD_CHANNELS)
RECORD_MODES = ("inherit", "off", "continuous", "motion", "both")
RECORD_STREAMS = (STREAM_MAIN, STREAM_SUB)


def new_id() -> str:
    return uuid4().hex[:12]


def _remote_port(value) -> int:
    try:
        port = int(value or 8765)
    except (TypeError, ValueError):
        port = 8765
    return min(65535, max(1024, port))


@dataclass
class DeviceInfo:
    manufacturer: str = ""
    model: str = ""
    firmware: str = ""
    serial: str = ""
    hardware: str = ""

    def display_name(self) -> str:
        parts = [p for p in (self.manufacturer, self.model) if p]
        return " ".join(parts) if parts else "ONVIF-камера"


@dataclass
class MediaProfile:
    token: str
    name: str = ""
    width: int = 0
    height: int = 0
    encoding: str = ""
    stream_uri: str = ""
    snapshot_uri: str = ""
    audio_encoding: str = ""
    audio_source: str = ""
    audio_encoder_token: str = ""

    @property
    def pixels(self) -> int:
        return max(self.width, 0) * max(self.height, 0)


@dataclass
class PtzPreset:
    token: str
    name: str = ""


@dataclass
class CropRect:
    """Нормированный прямоугольник кадра: координаты 0..1."""

    x: float = 0.0
    y: float = 0.0
    w: float = 1.0
    h: float = 1.0
    name: str = ""

    def clamp(self) -> "CropRect":
        x = min(max(float(self.x), 0.0), 0.99)
        y = min(max(float(self.y), 0.0), 0.99)
        w = min(max(float(self.w), 0.01), 1.0 - x)
        h = min(max(float(self.h), 0.01), 1.0 - y)
        return CropRect(x=x, y=y, w=w, h=h, name=self.name)

    def to_pixels(self, width: int, height: int) -> tuple[int, int, int, int]:
        rect = self.clamp()
        x = int(round(rect.x * width))
        y = int(round(rect.y * height))
        w = max(1, int(round(rect.w * width)))
        h = max(1, int(round(rect.h * height)))
        if x + w > width:
            w = max(1, width - x)
        if y + h > height:
            h = max(1, height - y)
        return x, y, w, h

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "CropRect":
        data = data or {}
        return cls(
            x=float(data.get("x", 0.0)),
            y=float(data.get("y", 0.0)),
            w=float(data.get("w", 1.0)),
            h=float(data.get("h", 1.0)),
            name=str(data.get("name") or ""),
        ).clamp()


@dataclass
class VisitLine:
    """Линия прохода в долях кадра канала: две точки от 0 до 1."""

    x1: float = 0.1
    y1: float = 0.5
    x2: float = 0.9
    y2: float = 0.5
    inside_positive: bool = True

    def valid(self) -> bool:
        return abs(self.x2 - self.x1) + abs(self.y2 - self.y1) > 0.02

    def clamp(self) -> "VisitLine":
        def unit(value: float) -> float:
            return min(1.0, max(0.0, float(value)))

        return VisitLine(unit(self.x1), unit(self.y1), unit(self.x2), unit(self.y2), bool(self.inside_positive))

    def to_dict(self) -> dict[str, Any]:
        return asdict(self.clamp())

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "VisitLine":
        data = data or {}
        return cls(
            x1=float(data.get("x1", 0.1)),
            y1=float(data.get("y1", 0.5)),
            x2=float(data.get("x2", 0.9)),
            y2=float(data.get("y2", 0.5)),
            inside_positive=bool(data.get("inside_positive", True)),
        ).clamp()


@dataclass
class VirtualChannel:
    camera_id: str
    index: int
    name: str
    crop: CropRect
    stream: str = STREAM_AUTO

    @property
    def key(self) -> str:
        return f"{self.camera_id}:{self.index}"


@dataclass
class Camera:
    id: str = field(default_factory=new_id)
    name: str = "Камера"
    host: str = ""
    port: int = 80
    username: str = ""
    password: str = ""
    onvif_path: str = "/onvif/device_service"
    manufacturer: str = ""
    model: str = ""
    firmware: str = ""
    serial: str = ""
    main_profile: str = ""
    sub_profile: str = ""
    main_rtsp: str = ""
    sub_rtsp: str = ""
    snapshot_uri: str = ""
    ptz_supported: bool = False
    enabled: bool = True
    recording_mode: str = "inherit"  # inherit | off | continuous | motion | both
    split_mode: str = SPLIT_NONE
    custom_crops: list[CropRect] = field(default_factory=list)
    channel_names: list[str] = field(default_factory=list)
    channel_streams: list[str] = field(default_factory=list)
    record_layout: str = RECORD_WHOLE  # whole | channels
    channel_record_modes: list[str] = field(default_factory=list)
    channel_record_streams: list[str] = field(default_factory=list)
    channel_detect_enabled: list[bool] = field(default_factory=list)
    channel_detect_person: list[bool] = field(default_factory=list)
    channel_detect_vehicle: list[bool] = field(default_factory=list)
    channel_detect_zones: list[list[CropRect]] = field(default_factory=list)
    channel_detect_exclude: list[list[CropRect]] = field(default_factory=list)
    channel_detect_min_size: list[float] = field(default_factory=list)
    channel_person_confidence: list[float] = field(default_factory=list)
    channel_vehicle_confidence: list[float] = field(default_factory=list)
    channel_visit_enabled: list[bool] = field(default_factory=list)
    channel_visit_lines: list[VisitLine] = field(default_factory=list)
    channel_visit_zones: list[CropRect] = field(default_factory=list)
    record_audio: bool = True
    audio_from_sub: bool = False
    audio_rtsp: str = ""
    audio_status: str = ""

    def records_per_channel(self) -> bool:
        return self.split_mode != SPLIT_NONE and self.record_layout == RECORD_CHANNELS

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["custom_crops"] = [c.to_dict() if isinstance(c, CropRect) else c for c in self.custom_crops]
        zones = []
        for group in self.channel_detect_zones:
            zones.append([z.to_dict() if isinstance(z, CropRect) else z for z in group])
        data["channel_detect_zones"] = zones
        excluded = []
        for group in self.channel_detect_exclude:
            excluded.append([z.to_dict() if isinstance(z, CropRect) else z for z in group])
        data["channel_detect_exclude"] = excluded
        data["channel_visit_lines"] = [
            line.to_dict() if isinstance(line, VisitLine) else line for line in self.channel_visit_lines
        ]
        data["channel_visit_zones"] = [
            zone.to_dict() if isinstance(zone, CropRect) else zone for zone in self.channel_visit_zones
        ]
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Camera":
        known = {f.name for f in cls.__dataclass_fields__.values()}  # type: ignore[attr-defined]
        filtered = {k: v for k, v in data.items() if k in known}
        crops_raw = filtered.pop("custom_crops", []) or []
        crops = [CropRect.from_dict(item) if isinstance(item, dict) else item for item in crops_raw]
        names = list(filtered.pop("channel_names", []) or [])
        streams = list(filtered.pop("channel_streams", []) or [])
        record_modes = list(filtered.pop("channel_record_modes", []) or [])
        record_streams = list(filtered.pop("channel_record_streams", []) or [])
        detect_enabled = list(filtered.pop("channel_detect_enabled", []) or [])
        detect_person = list(filtered.pop("channel_detect_person", []) or [])
        detect_vehicle = list(filtered.pop("channel_detect_vehicle", []) or [])
        detect_zones_raw = list(filtered.pop("channel_detect_zones", []) or [])
        detect_exclude_raw = list(filtered.pop("channel_detect_exclude", []) or [])
        detect_min_size = list(filtered.pop("channel_detect_min_size", []) or [])
        person_confidence = list(filtered.pop("channel_person_confidence", []) or [])
        vehicle_confidence = list(filtered.pop("channel_vehicle_confidence", []) or [])
        visit_enabled = list(filtered.pop("channel_visit_enabled", []) or [])
        visit_lines_raw = list(filtered.pop("channel_visit_lines", []) or [])
        visit_zones_raw = list(filtered.pop("channel_visit_zones", []) or [])
        layout_missing = "record_layout" not in data
        try:
            camera = cls(**filtered)
        except TypeError:
            filtered.pop("id", None)
            camera = cls(**{k: v for k, v in filtered.items() if k in known})
        try:
            camera.port = int(camera.port or 80)
        except (TypeError, ValueError):
            camera.port = 80
        camera.custom_crops = crops
        camera.channel_names = [str(n) for n in names]
        camera.channel_streams = [str(item) if str(item) in STREAM_CHOICES else STREAM_AUTO for item in streams]
        camera.channel_record_modes = [
            str(item) if str(item) in RECORD_MODES else "inherit" for item in record_modes
        ]
        camera.channel_record_streams = [
            str(item) if str(item) in RECORD_STREAMS else STREAM_MAIN for item in record_streams
        ]
        camera.channel_detect_enabled = [bool(item) for item in detect_enabled]
        camera.channel_detect_person = [bool(item) for item in detect_person]
        camera.channel_detect_vehicle = [bool(item) for item in detect_vehicle]
        zones: list[list[CropRect]] = []
        for group in detect_zones_raw:
            items = group if isinstance(group, list) else []
            zones.append([CropRect.from_dict(item) if isinstance(item, dict) else item for item in items])
        camera.channel_detect_zones = zones
        excluded: list[list[CropRect]] = []
        for group in detect_exclude_raw:
            items = group if isinstance(group, list) else []
            excluded.append([CropRect.from_dict(item) if isinstance(item, dict) else item for item in items])
        camera.channel_detect_exclude = excluded
        camera.channel_detect_min_size = [_as_float(item, 0.0) for item in detect_min_size]
        camera.channel_person_confidence = [_as_float(item, 0.0) for item in person_confidence]
        camera.channel_vehicle_confidence = [_as_float(item, 0.0) for item in vehicle_confidence]
        camera.channel_visit_enabled = [bool(item) for item in visit_enabled]
        camera.channel_visit_lines = [
            VisitLine.from_dict(item) if isinstance(item, dict) else item for item in visit_lines_raw
        ]
        camera.channel_visit_zones = [
            CropRect.from_dict(item) if isinstance(item, dict) else item for item in visit_zones_raw
        ]
        if camera.split_mode not in SPLIT_MODES:
            camera.split_mode = SPLIT_NONE
        if camera.record_layout not in RECORD_LAYOUTS:
            camera.record_layout = RECORD_WHOLE
        # Старые настройки двухлинзовой камеры без поля пишут каналы отдельно.
        if layout_missing and camera.split_mode != SPLIT_NONE:
            camera.record_layout = RECORD_CHANNELS
        if camera.split_mode == SPLIT_NONE:
            camera.record_layout = RECORD_WHOLE
        return camera

    def channels(self) -> list[VirtualChannel]:
        return build_virtual_channels(self)


def build_virtual_channels(camera: Camera) -> list[VirtualChannel]:
    names = list(camera.channel_names or [])

    def channel_name(index: int, default: str) -> str:
        if index < len(names) and names[index].strip():
            return names[index].strip()
        return default

    streams = list(camera.channel_streams or [])

    def channel_stream(index: int) -> str:
        if index < len(streams) and streams[index] in STREAM_CHOICES:
            return streams[index]
        return STREAM_AUTO

    mode = camera.split_mode if camera.split_mode in SPLIT_MODES else SPLIT_NONE
    if mode == SPLIT_TOP_BOTTOM:
        crops = [
            CropRect(0.0, 0.0, 1.0, 0.5, channel_name(0, f"{camera.name} / верх")),
            CropRect(0.0, 0.5, 1.0, 0.5, channel_name(1, f"{camera.name} / низ")),
        ]
    elif mode == SPLIT_LEFT_RIGHT:
        crops = [
            CropRect(0.0, 0.0, 0.5, 1.0, channel_name(0, f"{camera.name} / лево")),
            CropRect(0.5, 0.0, 0.5, 1.0, channel_name(1, f"{camera.name} / право")),
        ]
    elif mode == SPLIT_CUSTOM and camera.custom_crops:
        crops = []
        for i, crop in enumerate(camera.custom_crops):
            rect = crop.clamp() if isinstance(crop, CropRect) else CropRect.from_dict(crop)
            if not rect.name:
                rect.name = channel_name(i, f"{camera.name} / канал {i + 1}")
            crops.append(rect)
    else:
        crops = [CropRect(0.0, 0.0, 1.0, 1.0, camera.name)]

    channels: list[VirtualChannel] = []
    for index, crop in enumerate(crops):
        channels.append(
            VirtualChannel(
                camera_id=camera.id,
                index=index,
                name=crop.name or camera.name,
                crop=crop,
                stream=channel_stream(index),
            )
        )
    return channels


def camera_record_mode(camera: Camera, global_mode: str) -> str:
    if camera.recording_mode and camera.recording_mode != "inherit":
        return camera.recording_mode
    return global_mode or "off"


def channel_record_mode(camera: Camera, index: int, global_mode: str) -> str:
    parent = camera_record_mode(camera, global_mode)
    modes = camera.channel_record_modes or []
    if 0 <= index < len(modes) and modes[index] in RECORD_MODES and modes[index] != "inherit":
        return modes[index]
    return parent


def channel_detect_enabled(camera: Camera, index: int) -> bool:
    flags = camera.channel_detect_enabled or []
    if 0 <= index < len(flags):
        return bool(flags[index])
    return True


def channel_detect_classes(camera: Camera, index: int, settings: RecordingSettings) -> set[str]:
    classes: set[str] = set()
    person_flags = camera.channel_detect_person or []
    vehicle_flags = camera.channel_detect_vehicle or []
    person = bool(person_flags[index]) if 0 <= index < len(person_flags) else settings.detect_person
    vehicle = bool(vehicle_flags[index]) if 0 <= index < len(vehicle_flags) else settings.detect_vehicle
    if person:
        classes.add("person")
    if vehicle:
        classes.add("vehicle")
    return classes


def channel_visit_enabled(camera: Camera, index: int) -> bool:
    flags = camera.channel_visit_enabled or []
    if 0 <= index < len(flags):
        return bool(flags[index])
    return True


def channel_visit_line(camera: Camera, index: int) -> VisitLine | None:
    if not channel_visit_enabled(camera, index):
        return None
    lines = camera.channel_visit_lines or []
    if 0 <= index < len(lines):
        line = lines[index]
        if isinstance(line, VisitLine) and line.valid():
            return line
        if isinstance(line, dict):
            parsed = VisitLine.from_dict(line)
            return parsed if parsed.valid() else None
    return None


def channel_visit_zone(camera: Camera, index: int) -> CropRect | None:
    zones = camera.channel_visit_zones or []
    if 0 <= index < len(zones):
        zone = zones[index]
        rect = zone if isinstance(zone, CropRect) else CropRect.from_dict(zone)
        if rect.w < 0.99 or rect.h < 0.99 or rect.x > 0.01 or rect.y > 0.01:
            return rect
    return None


def channel_detect_zones(camera: Camera, index: int) -> list[CropRect]:
    groups = camera.channel_detect_zones or []
    if 0 <= index < len(groups):
        return list(groups[index] or [])
    return []


def channel_detect_exclude(camera: Camera, index: int) -> list[CropRect]:
    groups = camera.channel_detect_exclude or []
    if 0 <= index < len(groups):
        return [item for item in groups[index] or [] if isinstance(item, CropRect) and item.w > 0.01 and item.h > 0.01]
    return []


def channel_detect_min_size(camera: Camera, index: int, settings: RecordingSettings) -> float:
    values = camera.channel_detect_min_size or []
    if 0 <= index < len(values) and float(values[index] or 0) > 0:
        return float(values[index])
    return float(getattr(settings, "detect_min_size", 0.0015) or 0.0015)


def channel_class_confidence(camera: Camera, index: int, kind: str, settings: RecordingSettings) -> float:
    values = camera.channel_person_confidence if kind == "person" else camera.channel_vehicle_confidence
    if 0 <= index < len(values or []) and float(values[index] or 0) > 0:
        return float(values[index])
    return float(settings.detect_confidence)


def _as_float(value, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def channel_record_stream(camera: Camera, index: int) -> str:
    streams = camera.channel_record_streams or []
    if 0 <= index < len(streams) and streams[index] in RECORD_STREAMS:
        return streams[index]
    return STREAM_MAIN


def record_stream_url(camera: Camera, preference: str) -> str:
    if preference == STREAM_SUB:
        return camera.sub_rtsp or camera.main_rtsp
    return camera.main_rtsp or camera.sub_rtsp


@dataclass
class RecordingSettings:
    mode: str = "continuous"  # off | continuous | motion | both
    segment_minutes: int = 10
    storage_path: str = ""
    retention_days: int = 14  # 0 — срок хранения не ограничивать
    min_free_gb: float = 5.0  # сохраняется из старых настроек, очистка идёт по квоте
    max_archive_gb: float = 50.0
    motion_threshold: float = 12.0
    motion_min_area: float = 0.012
    motion_post_seconds: int = 20
    motion_pre_seconds: int = 8
    visit_journal: bool = True
    daily_summary: bool = False
    daily_summary_hour: int = 21
    container: str = "mkv"  # mkv | mp4
    smart_detect: bool = True
    detect_confidence: float = 0.45
    detect_person: bool = True
    detect_vehicle: bool = True
    detect_model: str = "yolov8n"
    detect_backend: str = "cpu"
    detect_overlay: bool = False
    detect_roi: bool = True
    detect_min_size: float = 0.0015
    stall_seconds: int = 20
    stall_alert_seconds: int = 30
    prevent_sleep: bool = True
    loud_sound: bool = False
    loud_sound_db: float = -18.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "RecordingSettings":
        known = {f.name for f in cls.__dataclass_fields__.values()}  # type: ignore[attr-defined]
        filtered = {k: v for k, v in data.items() if k in known}
        try:
            settings = cls(**filtered)
        except TypeError:
            settings = cls()
        try:
            settings.segment_minutes = max(1, int(settings.segment_minutes or 10))
        except (TypeError, ValueError):
            settings.segment_minutes = 10
        try:
            settings.max_archive_gb = float(settings.max_archive_gb)
        except (TypeError, ValueError):
            settings.max_archive_gb = 50.0
        if settings.max_archive_gb <= 0:
            settings.max_archive_gb = 50.0
        try:
            settings.retention_days = int(settings.retention_days)
        except (TypeError, ValueError):
            settings.retention_days = 14
        if settings.retention_days < 0:
            settings.retention_days = 0
        try:
            settings.motion_threshold = float(settings.motion_threshold)
        except (TypeError, ValueError):
            settings.motion_threshold = 12.0
        try:
            settings.motion_min_area = float(settings.motion_min_area)
        except (TypeError, ValueError):
            settings.motion_min_area = 0.012
        try:
            settings.motion_post_seconds = max(3, int(settings.motion_post_seconds or 20))
        except (TypeError, ValueError):
            settings.motion_post_seconds = 20
        try:
            settings.motion_pre_seconds = max(0, min(60, int(settings.motion_pre_seconds or 0)))
        except (TypeError, ValueError):
            settings.motion_pre_seconds = 8
        settings.visit_journal = bool(settings.visit_journal)
        settings.daily_summary = bool(settings.daily_summary)
        try:
            settings.daily_summary_hour = min(23, max(0, int(settings.daily_summary_hour or 21)))
        except (TypeError, ValueError):
            settings.daily_summary_hour = 21
        try:
            settings.detect_confidence = min(0.95, max(0.1, float(settings.detect_confidence or 0.45)))
        except (TypeError, ValueError):
            settings.detect_confidence = 0.45
        if settings.detect_model not in ("yolov8n", "yolov8s"):
            settings.detect_model = "yolov8n"
        if settings.detect_backend not in ("cpu", "opencl", "auto"):
            settings.detect_backend = "cpu"
        settings.detect_overlay = bool(settings.detect_overlay)
        settings.detect_roi = bool(settings.detect_roi)
        try:
            settings.detect_min_size = min(0.2, max(0.0, float(settings.detect_min_size or 0.0015)))
        except (TypeError, ValueError):
            settings.detect_min_size = 0.0015
        if settings.container not in ("mkv", "mp4"):
            settings.container = "mkv"
        if settings.mode not in ("off", "continuous", "motion", "both"):
            settings.mode = "continuous"
        try:
            settings.stall_seconds = max(8, int(settings.stall_seconds or 20))
        except (TypeError, ValueError):
            settings.stall_seconds = 20
        try:
            settings.stall_alert_seconds = max(10, int(settings.stall_alert_seconds or 30))
        except (TypeError, ValueError):
            settings.stall_alert_seconds = 30
        settings.prevent_sleep = bool(settings.prevent_sleep)
        return settings


@dataclass
class AppSettings:
    cameras: list[Camera] = field(default_factory=list)
    layout: int = 4
    selected_camera_id: str = ""
    selected_channel_key: str = ""
    recording: RecordingSettings = field(default_factory=RecordingSettings)
    snapshot_path: str = ""
    auto_connect: bool = True
    check_updates: bool = True
    show_tile_timestamp: bool = False
    raise_process_priority: bool = False
    autostart: bool = False
    close_to_tray: bool = True
    notify: dict = field(default_factory=dict)
    visit_journal_default_on: bool = False
    remote_enabled: bool = False
    remote_port: int = 8765
    remote_token: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "cameras": [c.to_dict() for c in self.cameras],
            "layout": self.layout,
            "selected_camera_id": self.selected_camera_id,
            "selected_channel_key": self.selected_channel_key,
            "recording": self.recording.to_dict(),
            "snapshot_path": self.snapshot_path,
            "auto_connect": self.auto_connect,
            "check_updates": self.check_updates,
            "show_tile_timestamp": self.show_tile_timestamp,
            "raise_process_priority": self.raise_process_priority,
            "autostart": self.autostart,
            "close_to_tray": self.close_to_tray,
            "notify": dict(self.notify or {}),
            "visit_journal_default_on": self.visit_journal_default_on,
            "remote_enabled": self.remote_enabled,
            "remote_port": self.remote_port,
            "remote_token": self.remote_token,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "AppSettings":
        cameras = [Camera.from_dict(item) for item in data.get("cameras") or []]
        recording = RecordingSettings.from_dict(data.get("recording") or {})
        try:
            layout = int(data.get("layout") or 4)
        except (TypeError, ValueError):
            layout = 4
        if layout not in (1, 4, 9, 16):
            layout = 4
        return cls(
            cameras=cameras,
            layout=layout,
            selected_camera_id=str(data.get("selected_camera_id") or ""),
            selected_channel_key=str(data.get("selected_channel_key") or ""),
            recording=recording,
            snapshot_path=str(data.get("snapshot_path") or ""),
            auto_connect=bool(data.get("auto_connect", True)),
            check_updates=bool(data.get("check_updates", True)),
            show_tile_timestamp=bool(data.get("show_tile_timestamp", False)),
            raise_process_priority=bool(data.get("raise_process_priority", False)),
            autostart=bool(data.get("autostart", False)),
            close_to_tray=bool(data.get("close_to_tray", True)),
            notify=dict(data.get("notify") or {}),
            visit_journal_default_on=bool(data.get("visit_journal_default_on", False)),
            remote_enabled=bool(data.get("remote_enabled", False)),
            remote_port=_remote_port(data.get("remote_port")),
            remote_token=str(data.get("remote_token") or ""),
        )


@dataclass
class DiscoveredDevice:
    endpoint: str
    xaddrs: list[str] = field(default_factory=list)
    scopes: list[str] = field(default_factory=list)
    types: str = ""
    host: str = ""
    port: int = 80
    name: str = ""
    hardware: str = ""
    location: str = ""
