"""Журнал событий детекции: движение, человек, транспорт."""

from __future__ import annotations

import json
import logging
import threading
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path

from nvr.paths import app_data_dir

log = logging.getLogger(__name__)

_LOCK = threading.Lock()


@dataclass
class DetectEvent:
    at: str
    camera_id: str
    channel_key: str
    channel_name: str
    kind: str
    confidence: float = 0.0
    snapshot: str = ""
    x: float = 0.0
    y: float = 0.0
    w: float = 0.0
    h: float = 0.0

    def to_dict(self) -> dict:
        return asdict(self)


def events_path() -> Path:
    return app_data_dir() / "events.jsonl"


def append_event(event: DetectEvent, path: Path | None = None) -> None:
    file_path = path or events_path()
    file_path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(event.to_dict(), ensure_ascii=False)
    with _LOCK:
        with file_path.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")


EVENT_LABELS = {
    "motion": "Движение",
    "person": "Человек",
    "vehicle": "Транспорт",
}


def event_moment(event: DetectEvent) -> datetime | None:
    try:
        return datetime.fromisoformat(event.at)
    except ValueError:
        return None


def filter_events(
    events: list[DetectEvent],
    *,
    kind: str = "",
    channel_keys: set[str] | None = None,
    start: datetime | None = None,
    end: datetime | None = None,
) -> list[DetectEvent]:
    chosen: list[DetectEvent] = []
    for event in events:
        if kind and event.kind != kind:
            continue
        if channel_keys is not None and event.channel_key not in channel_keys:
            continue
        moment = event_moment(event)
        if moment is None:
            continue
        if start is not None and moment < start:
            continue
        if end is not None and moment > end:
            continue
        chosen.append(event)
    return chosen


def load_events(path: Path | None = None, limit: int = 500) -> list[DetectEvent]:
    file_path = path or events_path()
    if not file_path.exists():
        return []
    items: list[DetectEvent] = []
    try:
        lines = file_path.read_text(encoding="utf-8").splitlines()
    except OSError:
        log.exception("Не удалось прочитать журнал событий")
        return []
    for line in lines[-limit:]:
        try:
            data = json.loads(line)
        except json.JSONDecodeError:
            continue
        items.append(
            DetectEvent(
                at=str(data.get("at") or ""),
                camera_id=str(data.get("camera_id") or ""),
                channel_key=str(data.get("channel_key") or ""),
                channel_name=str(data.get("channel_name") or ""),
                kind=str(data.get("kind") or ""),
                confidence=float(data.get("confidence") or 0.0),
                snapshot=str(data.get("snapshot") or ""),
                x=float(data.get("x") or 0.0),
                y=float(data.get("y") or 0.0),
                w=float(data.get("w") or 0.0),
                h=float(data.get("h") or 0.0),
            )
        )
    return items


def make_event(
    camera_id: str,
    channel_key: str,
    channel_name: str,
    kind: str,
    confidence: float = 0.0,
    box: tuple[float, float, float, float] | None = None,
) -> DetectEvent:
    x, y, w, h = box or (0.0, 0.0, 0.0, 0.0)
    return DetectEvent(
        at=datetime.now().isoformat(timespec="seconds"),
        camera_id=camera_id,
        channel_key=channel_key,
        channel_name=channel_name,
        kind=kind,
        confidence=confidence,
        x=x,
        y=y,
        w=w,
        h=h,
    )


def allowed_snapshot_path(path: Path) -> bool:
    """Снимок события можно отдать наружу только из каталога данных программы."""
    try:
        resolved = path.resolve()
    except OSError:
        return False
    if resolved.suffix.lower() not in {".jpg", ".jpeg", ".png"}:
        return False
    try:
        resolved.relative_to(app_data_dir().resolve())
    except ValueError:
        return False
    return resolved.is_file()


def event_id(event: DetectEvent) -> str:
    stamp = event.at.replace(":", "").replace("-", "")
    channel = event.channel_key.replace(":", "-")
    return f"{stamp}_{channel}_{event.kind}"


def save_event_snapshot(event: DetectEvent, frame, crop=None, detections=None) -> DetectEvent:
    if frame is None:
        return event
    try:
        import cv2

        from nvr.streams.crop import crop_frame

        region = crop_frame(frame, crop)
        if detections:
            from nvr.detect.objects import draw_detections

            region = draw_detections(region, detections)
        ok, encoded = cv2.imencode(".jpg", region)
        if not ok:
            return event
        folder = app_data_dir() / "event-snaps"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{event_id(event)}.jpg"
        path.write_bytes(encoded.tobytes())
        event.snapshot = str(path)
    except Exception:
        log.exception("Не удалось сохранить снимок события")
    return event
