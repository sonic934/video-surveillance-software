"""Каталог архивных записей: камера / дата / файл."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from nvr.archive.kinds import read_kind
from nvr.recorder.storage import VIDEO_SUFFIXES

STAMP_RE = re.compile(r"(?P<stamp>\d{8}_\d{6})")
CHANNEL_RE = re.compile(r"_ch(?P<index>\d+)_\d{8}_\d{6}$")


@dataclass
class RecordingItem:
    path: Path
    camera_id: str
    camera_name: str
    started_at: datetime
    size_bytes: int
    ended_at: datetime | None = None
    channel_index: int | None = None
    kind: str = "continuous"

    @property
    def date_key(self) -> str:
        return self.started_at.strftime("%Y-%m-%d")


def parse_channel_index(path: Path) -> int | None:
    match = CHANNEL_RE.search(path.stem)
    if not match:
        return None
    return int(match.group("index"))


def parse_started_at(path: Path) -> datetime:
    match = STAMP_RE.search(path.stem)
    if match:
        try:
            return datetime.strptime(match.group("stamp"), "%Y%m%d_%H%M%S")
        except ValueError:
            pass
    try:
        return datetime.fromtimestamp(path.stat().st_mtime)
    except OSError:
        return datetime.now()


def camera_dir(storage: Path, camera_id: str, camera_name: str) -> Path:
    safe = "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in camera_name).strip("_") or camera_id
    return Path(storage) / f"{safe}_{camera_id}"


def list_recordings(
    storage: Path,
    camera_id: str | None = None,
    date_key: str | None = None,
) -> list[RecordingItem]:
    storage = Path(storage)
    items: list[RecordingItem] = []
    if not storage.exists():
        return items
    for path in storage.rglob("*"):
        if not path.is_file() or path.suffix.lower() not in VIDEO_SUFFIXES:
            continue
        parent = path.parent
        folder = parent.name if parent.name[:4].isdigit() and "-" in parent.name else parent.parent.name
        cam_folder = parent.parent.name if parent.name[:4].isdigit() else parent.name
        cam_id = cam_folder.rsplit("_", 1)[-1] if "_" in cam_folder else cam_folder
        cam_name = cam_folder[: -(len(cam_id) + 1)] if cam_folder.endswith("_" + cam_id) else cam_folder
        if camera_id and cam_id != camera_id and not path.name.startswith(f"{camera_id}_"):
            continue
        try:
            size_bytes = path.stat().st_size
        except OSError:
            # Файл ещё пишется или временно недоступен: остальные записи всё равно показываем.
            continue
        if size_bytes <= 0:
            continue
        started = parse_started_at(path)
        item = RecordingItem(
            path=path,
            camera_id=cam_id,
            camera_name=cam_name or cam_id,
            started_at=started,
            size_bytes=size_bytes,
            channel_index=parse_channel_index(path),
            kind=read_kind(path),
        )
        if date_key and item.date_key != date_key:
            continue
        items.append(item)
    items.sort(key=lambda item: item.started_at)
    _fill_end_times(items)
    return items


def probe_media_seconds(path: Path) -> float | None:
    """Длительность уже записанного файла. None, если файл ещё нельзя разобрать."""
    try:
        import av

        with av.open(str(path), mode="r", timeout=(2.0, 2.0)) as container:
            stream = next((item for item in container.streams if item.type == "video"), None)
            if stream is not None and stream.duration and stream.time_base:
                seconds = float(stream.duration * stream.time_base)
                if seconds > 0:
                    return seconds
            if container.duration and container.duration > 0:
                return float(container.duration) / 1_000_000.0
    except Exception:
        return None
    return None


def _fill_end_times(items: list[RecordingItem]) -> None:
    grouped: dict[str, list[RecordingItem]] = {}
    for item in items:
        grouped.setdefault(f"{item.camera_id}:{item.channel_index}", []).append(item)
    for group in grouped.values():
        group.sort(key=lambda item: item.started_at)
        for index, item in enumerate(group):
            if index + 1 < len(group):
                item.ended_at = group[index + 1].started_at
            else:
                try:
                    item.ended_at = datetime.fromtimestamp(item.path.stat().st_mtime)
                except OSError:
                    item.ended_at = datetime.now()
                if item.ended_at <= item.started_at:
                    item.ended_at = datetime.now()
            probed = probe_media_seconds(item.path)
            if probed and probed > 0:
                media_end = item.started_at + timedelta(seconds=probed)
                if index + 1 < len(group):
                    # Закрытый файл не растягиваем до следующего сегмента: иначе seek попадает за конец записи.
                    if media_end > item.started_at:
                        item.ended_at = min(item.ended_at or media_end, media_end)
                elif item.ended_at is None:
                    item.ended_at = media_end
                elif media_end + timedelta(seconds=2) < item.ended_at:
                    # Файл уже закрыт, а время изменения позже конца записи.
                    # Так бывает, если имя содержит время начала, а часы проверки ушли вперёд.
                    item.ended_at = media_end
                elif media_end > item.ended_at:
                    item.ended_at = media_end
            if item.ended_at is None or item.ended_at <= item.started_at:
                item.ended_at = item.started_at + timedelta(seconds=1)


def list_dates(storage: Path, camera_id: str | None = None) -> list[str]:
    dates = {item.date_key for item in list_recordings(storage, camera_id=camera_id)}
    return sorted(dates, reverse=True)
