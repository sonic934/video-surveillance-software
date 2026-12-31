"""Экспорт выбранного интервала архива в один файл."""

from __future__ import annotations

import subprocess
import tempfile
from datetime import datetime
from pathlib import Path

from nvr.archive.timeline import TimelineSegment
from nvr.recorder.ffmpeg import find_ffmpeg
from nvr.winproc import hidden_kwargs


def overlapping(segments: list[TimelineSegment], start: datetime, end: datetime) -> list[TimelineSegment]:
    return [item for item in segments if item.ended_at > start and item.started_at < end]


def export_interval(
    segments: list[TimelineSegment],
    start: datetime,
    end: datetime,
    dest: Path,
) -> None:
    chosen = overlapping(segments, start, end)
    if not chosen:
        raise FileNotFoundError("В выбранном интервале нет записей")
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg = find_ffmpeg()
    first = chosen[0]
    offset = max(0.0, (start - first.started_at).total_seconds())
    duration = max(0.2, (end - start).total_seconds())
    with tempfile.TemporaryDirectory() as tmp:
        listing = Path(tmp) / "concat.txt"
        lines = []
        for item in chosen:
            escaped = item.path.as_posix().replace("'", r"'\''")
            lines.append(f"file '{escaped}'")
        listing.write_text("\n".join(lines) + "\n", encoding="utf-8")
        command = [
            ffmpeg,
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(listing),
            "-ss",
            f"{offset:.3f}",
            "-t",
            f"{duration:.3f}",
            "-c",
            "copy",
            str(dest),
        ]
        result = subprocess.run(
            command,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=120,
            **hidden_kwargs(),
        )
        if result.returncode == 0 and dest.exists() and dest.stat().st_size > 0:
            return
        command[-2] = "libx264"
        command.insert(-1, "-preset")
        command.insert(-1, "veryfast")
        # Rebuild with re-encode: replace trailing copy args.
        from nvr.audio import probe_audio

        command = [
            ffmpeg,
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(listing),
            "-ss",
            f"{offset:.3f}",
            "-t",
            f"{duration:.3f}",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
        ]
        if probe_audio(str(chosen[0].path)).present:
            command += ["-c:a", "aac", "-b:a", "64k"]
        else:
            command += ["-an"]
        command.append(str(dest))
        result = subprocess.run(
            command,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=180,
            **hidden_kwargs(),
        )
        if result.returncode != 0 or not dest.exists() or dest.stat().st_size <= 0:
            detail = (result.stderr or b"").decode("utf-8", errors="replace")[-300:]
            raise OSError(detail or "Не удалось экспортировать интервал")
