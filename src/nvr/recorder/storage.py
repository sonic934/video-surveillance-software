"""Контроль места на диске и срока хранения записей."""

from __future__ import annotations

import logging
import shutil
import time
from pathlib import Path

log = logging.getLogger(__name__)

VIDEO_SUFFIXES = {".mkv", ".mp4", ".avi", ".mov"}


def iter_recordings(root: Path) -> list[Path]:
    if not root.exists():
        return []
    files: list[Path] = []
    for path in root.rglob("*"):
        if path.is_file() and path.suffix.lower() in VIDEO_SUFFIXES:
            files.append(path)
    files.sort(key=lambda p: p.stat().st_mtime)
    return files


def free_gb(path: Path) -> float:
    path.mkdir(parents=True, exist_ok=True)
    usage = shutil.disk_usage(path)
    return usage.free / (1024 ** 3)


def cleanup_storage(
    root: Path,
    retention_days: int = 14,
    min_free_gb: float = 5.0,
    now: float | None = None,
) -> list[Path]:
    """Удаляет самые старые записи при превышении срока или нехватке места."""
    deleted: list[Path] = []
    root = Path(root)
    if not root.exists():
        return deleted
    now = time.time() if now is None else now
    files = iter_recordings(root)

    if retention_days and retention_days > 0:
        max_age = retention_days * 86400
        remain: list[Path] = []
        for path in files:
            try:
                age = now - path.stat().st_mtime
            except OSError:
                continue
            if age > max_age:
                if _unlink(path):
                    deleted.append(path)
            else:
                remain.append(path)
        files = remain

    guard = 0
    while files and free_gb(root) < float(min_free_gb) and guard < 10000:
        oldest = files.pop(0)
        if _unlink(oldest):
            deleted.append(oldest)
        guard += 1
    _remove_empty_dirs(root)
    return deleted


def _unlink(path: Path) -> bool:
    try:
        path.unlink()
        log.info("Удалена старая запись: %s", path)
        return True
    except OSError:
        log.exception("Не удалось удалить %s", path)
        return False


def _remove_empty_dirs(root: Path) -> None:
    if not root.exists():
        return
    for path in sorted(root.rglob("*"), reverse=True):
        if path.is_dir():
            try:
                next(path.iterdir())
            except StopIteration:
                try:
                    path.rmdir()
                except OSError:
                    pass
            except OSError:
                pass
