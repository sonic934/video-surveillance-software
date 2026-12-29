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
            )
        )
    return items


def make_event(camera_id: str, channel_key: str, channel_name: str, kind: str, confidence: float = 0.0) -> DetectEvent:
    return DetectEvent(
        at=datetime.now().isoformat(timespec="seconds"),
        camera_id=camera_id,
        channel_key=channel_key,
        channel_name=channel_name,
        kind=kind,
        confidence=confidence,
    )
