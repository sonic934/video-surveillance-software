"""Журнал пропусков записи: когда канал молчал и когда снова начал писать."""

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
class RecordingGap:
    started_at: str
    ended_at: str = ""
    camera_id: str = ""
    channel_key: str = ""
    channel_name: str = ""
    reason: str = ""
    recovered: bool = False

    def to_dict(self) -> dict:
        return asdict(self)

    @property
    def duration_seconds(self) -> float:
        start = _parse(self.started_at)
        end = _parse(self.ended_at) if self.ended_at else datetime.now()
        if start is None or end is None:
            return 0.0
        return max(0.0, (end - start).total_seconds())


def gaps_path() -> Path:
    return app_data_dir() / "recording_gaps.jsonl"


def _parse(value: str) -> datetime | None:
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def append_gap(gap: RecordingGap, path: Path | None = None) -> None:
    file_path = path or gaps_path()
    file_path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(gap.to_dict(), ensure_ascii=False)
    with _LOCK:
        with file_path.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")


def close_gap(channel_key: str, ended_at: str | None = None, path: Path | None = None) -> RecordingGap | None:
    """Закрывает последний открытый пропуск канала и дописывает итоговую строку."""
    items = load_gaps(path=path, limit=0)
    open_gap = None
    for item in reversed(items):
        if item.channel_key == channel_key and not item.recovered:
            open_gap = item
            break
    if open_gap is None:
        return None
    closed = RecordingGap(
        started_at=open_gap.started_at,
        ended_at=ended_at or datetime.now().isoformat(timespec="seconds"),
        camera_id=open_gap.camera_id,
        channel_key=open_gap.channel_key,
        channel_name=open_gap.channel_name,
        reason=open_gap.reason,
        recovered=True,
    )
    append_gap(closed, path=path)
    return closed


def load_gaps(path: Path | None = None, limit: int = 400) -> list[RecordingGap]:
    file_path = path or gaps_path()
    if not file_path.exists():
        return []
    items: list[RecordingGap] = []
    try:
        lines = file_path.read_text(encoding="utf-8").splitlines()
    except OSError:
        log.exception("Не удалось прочитать журнал пропусков записи")
        return []
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            data = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(data, dict):
            continue
        items.append(
            RecordingGap(
                started_at=str(data.get("started_at") or ""),
                ended_at=str(data.get("ended_at") or ""),
                camera_id=str(data.get("camera_id") or ""),
                channel_key=str(data.get("channel_key") or ""),
                channel_name=str(data.get("channel_name") or ""),
                reason=str(data.get("reason") or ""),
                recovered=bool(data.get("recovered")),
            )
        )
    if limit and limit > 0:
        return items[-limit:]
    return items


def open_gaps(path: Path | None = None) -> list[RecordingGap]:
    latest: dict[str, RecordingGap] = {}
    for item in load_gaps(path=path, limit=0):
        latest[item.channel_key] = item
    return [item for item in latest.values() if not item.recovered]


def format_gap_report(path: Path | None = None, limit: int = 200) -> str:
    items = load_gaps(path=path, limit=limit)
    if not items:
        return "Пропусков записи нет."
    lines = ["Пропуски записи", ""]
    for item in items:
        start = item.started_at.replace("T", " ")
        if item.recovered:
            end = (item.ended_at or "").replace("T", " ")
            seconds = int(item.duration_seconds)
            lines.append(
                f"{start} — {end}  {item.channel_name or item.channel_key}: "
                f"{item.reason or 'запись остановилась'}, простой {seconds} с"
            )
        else:
            lines.append(
                f"{start} — сейчас  {item.channel_name or item.channel_key}: "
                f"{item.reason or 'запись не идёт'}"
            )
    return "\n".join(lines)
