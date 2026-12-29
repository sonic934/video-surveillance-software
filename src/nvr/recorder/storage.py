"""Контроль квоты архива, срока хранения и аварийного запаса места на диске."""

from __future__ import annotations

import logging
import shutil
import time
from pathlib import Path

log = logging.getLogger(__name__)

VIDEO_SUFFIXES = {".mkv", ".mp4", ".avi", ".mov"}
EMERGENCY_FREE_GB = 1.0
ACTIVE_FILE_SECONDS = 30


def iter_recordings(root: Path) -> list[Path]:
    if not root.exists():
        return []
    files: list[Path] = []
    for path in root.rglob("*"):
        if path.is_file() and path.suffix.lower() in VIDEO_SUFFIXES:
            files.append(path)
    files.sort(key=lambda p: _mtime(p))
    return files


def archive_usage_bytes(root: Path) -> int:
    """Суммарный размер файлов в папке архива."""
    root = Path(root)
    if not root.exists():
        return 0
    total = 0
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        try:
            total += path.stat().st_size
        except OSError:
            continue
    return total


def archive_usage_gb(root: Path) -> float:
    return archive_usage_bytes(root) / (1024 ** 3)


def format_archive_usage(used_bytes: int, quota_gb: float) -> str:
    """Подпись объёма архива. Пока записей меньше гигабайта, показываем мегабайты."""
    quota = float(quota_gb or 50)
    if used_bytes < 1024 ** 3:
        used_mb = used_bytes / (1024 ** 2)
        return f"Архив: {used_mb:.1f} МБ из {quota:.0f} ГБ"
    return f"Архив: {used_bytes / (1024 ** 3):.1f} из {quota:.0f} ГБ"


def free_gb(path: Path) -> float:
    path = Path(path)
    path.mkdir(parents=True, exist_ok=True)
    usage = shutil.disk_usage(path)
    return usage.free / (1024 ** 3)


def cleanup_storage(
    root: Path,
    retention_days: int = 0,
    max_archive_gb: float = 50.0,
    emergency_free_gb: float = EMERGENCY_FREE_GB,
    min_free_gb: float | None = None,
    now: float | None = None,
    protected: set[Path] | list[Path] | None = None,
) -> list[Path]:
    """Удаляет самые старые сегменты всех камер, пока архив не уложится в лимиты.

    Порядок: срок хранения, затем квота архива, затем аварийный запас свободного места.
    Файл, который ещё пишется, не удаляется, пока есть более старые сегменты.
    ``protected`` — текущие сегменты живых заданий записи: их нельзя удалять,
    даже если метка времени файла отстала.
    ``min_free_gb`` оставлен только для старых вызовов и не используется как квота.
    """
    del min_free_gb
    deleted: list[Path] = []
    root = Path(root)
    if not root.exists():
        return deleted
    now = time.time() if now is None else now
    locked = {Path(item).resolve() for item in (protected or [])}
    files = iter_recordings(root)

    if retention_days and retention_days > 0:
        max_age = retention_days * 86400
        remain: list[Path] = []
        for path in files:
            try:
                age = now - path.stat().st_mtime
            except OSError:
                continue
            if age > max_age and not _is_active(path, now, locked):
                if _unlink(path):
                    deleted.append(path)
            else:
                remain.append(path)
        files = remain

    quota_bytes = max(0.0, float(max_archive_gb)) * (1024 ** 3)
    usage = archive_usage_bytes(root)
    files = [path for path in files if path.exists()]
    guard = 0
    while files and quota_bytes > 0 and usage > quota_bytes and guard < 10000:
        oldest = _oldest_deletable(files, now, locked)
        if oldest is None:
            break
        files.remove(oldest)
        size = _size(oldest)
        if _unlink(oldest):
            deleted.append(oldest)
            usage = max(0, usage - size)
        guard += 1

    files = [path for path in iter_recordings(root) if path.exists()]
    guard = 0
    while files and free_gb(root) < float(emergency_free_gb) and guard < 10000:
        oldest = _oldest_deletable(files, now, locked)
        if oldest is None:
            break
        files.remove(oldest)
        if _unlink(oldest):
            deleted.append(oldest)
        guard += 1

    _remove_empty_dirs(root)
    return deleted


def _oldest_deletable(files: list[Path], now: float, locked: set[Path] | None = None) -> Path | None:
    for path in files:
        if path.exists() and not _is_active(path, now, locked):
            return path
    return None


def _is_active(path: Path, now: float, locked: set[Path] | None = None) -> bool:
    try:
        resolved = path.resolve()
    except OSError:
        resolved = path
    if locked and resolved in locked:
        return True
    try:
        return now - path.stat().st_mtime < ACTIVE_FILE_SECONDS
    except OSError:
        return False


def _mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def _size(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return 0


def _unlink(path: Path) -> bool:
    try:
        path.unlink()
        sidecar = Path(str(path) + ".kind")
        if sidecar.exists():
            sidecar.unlink()
        log.info("Удалена старая запись: %s", path)
        return True
    except OSError:
        log.exception("Не удалось удалить %s", path)
        return False


def _remove_empty_dirs(root: Path) -> None:
    if not root.exists():
        return
    now = time.time()
    for path in sorted(root.rglob("*"), reverse=True):
        if path.is_dir():
            try:
                # Только что созданная папка дня ещё пустая: ffmpeg открывает сегмент чуть позже.
                if now - path.stat().st_mtime < ACTIVE_FILE_SECONDS:
                    continue
                next(path.iterdir())
            except StopIteration:
                try:
                    path.rmdir()
                except OSError:
                    pass
            except OSError:
                pass
