"""Каталог архивных записей: камера / дата / файл."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from nvr.recorder.storage import VIDEO_SUFFIXES

STAMP_RE = re.compile(r"(?P<stamp>\d{8}_\d{6})")


@dataclass
class RecordingItem:
    path: Path
    camera_id: str
    camera_name: str
    started_at: datetime
    size_bytes: int

    @property
    def date_key(self) -> str:
        return self.started_at.strftime("%Y-%m-%d")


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
        if camera_id and cam_id != camera_id and camera_id not in path.as_posix():
            continue
        started = parse_started_at(path)
        item = RecordingItem(
            path=path,
            camera_id=cam_id,
            camera_name=cam_name or cam_id,
            started_at=started,
            size_bytes=path.stat().st_size,
        )
        if date_key and item.date_key != date_key:
            continue
        items.append(item)
    items.sort(key=lambda item: item.started_at)
    return items


def list_dates(storage: Path, camera_id: str | None = None) -> list[str]:
    dates = {item.date_key for item in list_recordings(storage, camera_id=camera_id)}
    return sorted(dates, reverse=True)
