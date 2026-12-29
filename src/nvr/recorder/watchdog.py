"""Сторож записи: файл должен расти, иначе ffmpeg перезапускается."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

HEALTH_OFF = "off"
HEALTH_STARTING = "starting"
HEALTH_OK = "ok"
HEALTH_STALLED = "stalled"
HEALTH_ERROR = "error"

HEALTH_LABELS = {
    HEALTH_OFF: "запись выкл",
    HEALTH_STARTING: "запись запускается",
    HEALTH_OK: "запись идёт",
    HEALTH_STALLED: "запись зависла",
    HEALTH_ERROR: "запись не идёт",
}


@dataclass
class OutputSnapshot:
    path: Path | None
    size: int
    mtime: float


def newest_output(paths: list[Path]) -> OutputSnapshot:
    newest: Path | None = None
    newest_mtime = -1.0
    size = 0
    for path in paths:
        try:
            stat = path.stat()
        except OSError:
            continue
        if stat.st_mtime >= newest_mtime:
            newest = path
            newest_mtime = stat.st_mtime
            size = stat.st_size
    return OutputSnapshot(newest, size, newest_mtime if newest is not None else 0.0)


def file_grew(previous: OutputSnapshot, current: OutputSnapshot) -> bool:
    if current.path is None:
        return False
    if previous.path is None:
        return current.size > 0
    if current.path != previous.path:
        return current.size > 0
    return current.size > previous.size


def is_stalled(
    *,
    started_mono: float,
    last_growth_mono: float,
    now_mono: float,
    stall_seconds: float,
    grace_seconds: float,
) -> bool:
    if started_mono <= 0:
        return False
    if now_mono - started_mono < grace_seconds:
        return False
    return now_mono - last_growth_mono >= max(3.0, float(stall_seconds))
