"""Журнал пришёл / ушёл: пересечения линии или зоны."""

from __future__ import annotations

import csv
import html
import json
import logging
import threading
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path

from nvr.paths import app_data_dir

log = logging.getLogger(__name__)

_LOCK = threading.Lock()

DIRECTION_LABELS = {
    "вошёл": "вошёл",
    "вышел": "вышел",
    "заехал": "заехал",
    "выехал": "выехал",
}


@dataclass
class VisitEvent:
    at: str
    camera_id: str
    channel_key: str
    channel_name: str
    kind: str
    direction: str
    confidence: float = 0.0
    snapshot: str = ""
    track_id: int = 0
    x: float = 0.0
    y: float = 0.0
    w: float = 0.0
    h: float = 0.0
    ended_at: str = ""
    duration_seconds: float = 0.0

    def to_dict(self) -> dict:
        return asdict(self)


def journal_path() -> Path:
    return app_data_dir() / "visits.jsonl"


def append_visit(event: VisitEvent, path: Path | None = None) -> None:
    file_path = path or journal_path()
    file_path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(event.to_dict(), ensure_ascii=False)
    with _LOCK:
        with file_path.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")


def load_visits(path: Path | None = None, limit: int = 4000) -> list[VisitEvent]:
    file_path = path or journal_path()
    if not file_path.exists():
        return []
    items: list[VisitEvent] = []
    try:
        lines = file_path.read_text(encoding="utf-8").splitlines()
    except OSError:
        log.exception("Не удалось прочитать журнал посещений")
        return []
    for line in lines[-limit:]:
        try:
            data = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(data, dict):
            continue
        try:
            duration = float(data.get("duration_seconds") or 0.0)
            if duration < 0 or duration > 7 * 24 * 3600:
                duration = 0.0
            items.append(
                VisitEvent(
                    at=str(data.get("at") or ""),
                    camera_id=str(data.get("camera_id") or ""),
                    channel_key=str(data.get("channel_key") or ""),
                    channel_name=str(data.get("channel_name") or ""),
                    kind=str(data.get("kind") or ""),
                    direction=str(data.get("direction") or ""),
                    confidence=float(data.get("confidence") or 0.0),
                    snapshot=str(data.get("snapshot") or ""),
                    track_id=int(data.get("track_id") or 0),
                    x=float(data.get("x") or 0.0),
                    y=float(data.get("y") or 0.0),
                    w=float(data.get("w") or 0.0),
                    h=float(data.get("h") or 0.0),
                    ended_at=str(data.get("ended_at") or ""),
                    duration_seconds=duration,
                )
            )
        except (TypeError, ValueError, OverflowError):
            log.warning("Пропущена повреждённая строка журнала")
            continue
    return items


def visit_moment(event: VisitEvent) -> datetime | None:
    return parse_local_time(event.at)


def parse_local_time(value: str | datetime | None) -> datetime | None:
    """Журнал хранит местное время. Пояс, если он есть, переводится в местные часы."""
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        moment = value
    else:
        try:
            moment = datetime.fromisoformat(str(value))
        except ValueError:
            return None
    if moment.tzinfo is not None:
        moment = moment.astimezone().replace(tzinfo=None)
    return moment


def filter_visits(
    events: list[VisitEvent],
    *,
    kind: str = "",
    direction: str = "",
    channel_keys: set[str] | None = None,
    start: datetime | None = None,
    end: datetime | None = None,
) -> list[VisitEvent]:
    chosen: list[VisitEvent] = []
    for event in events:
        if kind and event.kind != kind:
            continue
        if direction and event.direction != direction:
            continue
        if channel_keys is not None and event.channel_key not in channel_keys:
            continue
        moment = visit_moment(event)
        if moment is None:
            continue
        start_at = parse_local_time(start)
        end_at = parse_local_time(end)
        if start_at is not None and moment < start_at:
            continue
        if end_at is not None and moment > end_at:
            continue
        chosen.append(event)
    return chosen


def save_visit_snapshot(event: VisitEvent, frame, crop=None, detections=None) -> VisitEvent:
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
        folder = app_data_dir() / "visit-snaps"
        folder.mkdir(parents=True, exist_ok=True)
        stamp = event.at.replace(":", "").replace("-", "")
        path = folder / f"{stamp}_{event.channel_key.replace(':', '-')}_{event.direction}.jpg"
        path.write_bytes(encoded.tobytes())
        event.snapshot = str(path)
    except Exception:
        log.exception("Не удалось сохранить снимок прохода")
    return event


def export_csv(events: list[VisitEvent], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle, delimiter=";")
        writer.writerow(["время", "канал", "тип", "направление", "уверенность", "снимок"])
        for event in events:
            writer.writerow(
                [
                    event.at.replace("T", " "),
                    event.channel_name,
                    "человек" if event.kind == "person" else "транспорт",
                    event.direction,
                    f"{event.confidence:.2f}",
                    event.snapshot,
                ]
            )


def export_html(events: list[VisitEvent], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = []
    for event in events:
        snap = ""
        if event.snapshot and Path(event.snapshot).exists():
            snap = f'<img src="{html.escape(Path(event.snapshot).as_uri())}" width="240">'
        kind = "человек" if event.kind == "person" else "транспорт"
        rows.append(
            "<tr>"
            f"<td>{html.escape(event.at.replace('T', ' '))}</td>"
            f"<td>{html.escape(event.channel_name)}</td>"
            f"<td>{html.escape(kind)}</td>"
            f"<td>{html.escape(event.direction)}</td>"
            f"<td>{event.confidence:.2f}</td>"
            f"<td>{snap}</td>"
            "</tr>"
        )
    body = "\n".join(rows) or "<tr><td colspan='6'>Записей нет</td></tr>"
    path.write_text(
        "<!DOCTYPE html><html lang='ru'><head><meta charset='utf-8'>"
        "<title>Журнал посещений</title>"
        "<style>body{font-family:sans-serif} table{border-collapse:collapse} "
        "td,th{border:1px solid #ccc;padding:6px;vertical-align:top}</style>"
        "</head><body><h1>Журнал: кто пришёл и кто ушёл</h1>"
        "<table><tr><th>Время</th><th>Канал</th><th>Тип</th><th>Направление</th>"
        f"<th>Уверенность</th><th>Снимок</th></tr>{body}</table></body></html>",
        encoding="utf-8",
    )


def backfill_from_events(events_file: Path | None = None, visits_file: Path | None = None) -> int:
    """Переносит уже записанные события человека и транспорта в журнал."""
    from nvr.events import load_events

    existing = {
        (item.at, item.channel_key, item.kind)
        for item in load_visits(visits_file, limit=100000)
    }
    pending: list[VisitEvent] = []
    for event in load_events(events_file, limit=100000):
        if event.kind not in ("person", "vehicle"):
            continue
        marker = (event.at, event.channel_key, event.kind)
        if marker in existing:
            continue
        pending.append(
            VisitEvent(
                at=event.at,
                camera_id=event.camera_id,
                channel_key=event.channel_key,
                channel_name=event.channel_name,
                kind=event.kind,
                direction="появился" if event.kind == "person" else "проехал",
                confidence=event.confidence,
                snapshot=event.snapshot,
                x=event.x,
                y=event.y,
                w=event.w,
                h=event.h,
            )
        )
        existing.add(marker)
    if pending:
        file_path = visits_file or journal_path()
        file_path.parent.mkdir(parents=True, exist_ok=True)
        lines = "".join(json.dumps(item.to_dict(), ensure_ascii=False) + "\n" for item in pending)
        with _LOCK:
            with file_path.open("a", encoding="utf-8") as handle:
                handle.write(lines)
    return len(pending)


def daily_counts(events: list[VisitEvent], day: datetime | None = None) -> dict[str, int]:
    day = day or datetime.now()
    key = day.strftime("%Y-%m-%d")
    counts = {"вошёл": 0, "вышел": 0, "заехал": 0, "выехал": 0, "человек": 0, "транспорт": 0}
    for event in events:
        moment = visit_moment(event)
        if moment is None or moment.strftime("%Y-%m-%d") != key:
            continue
        counts[event.direction] = counts.get(event.direction, 0) + 1
        if event.kind == "person":
            counts["человек"] += 1
        elif event.kind == "vehicle":
            counts["транспорт"] += 1
    return counts
