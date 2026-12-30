"""Маска ложных срабатываний: области, которые нельзя снова считать тревогой."""

from __future__ import annotations

import json
import logging
import threading
from pathlib import Path

from nvr.detect.objects import Detection
from nvr.detect.tracker import iou
from nvr.paths import app_data_dir

log = logging.getLogger(__name__)

_LOCK = threading.Lock()


def suppress_path() -> Path:
    return app_data_dir() / "detect_suppress.json"


def load_masks(path: Path | None = None) -> dict[str, list[dict]]:
    file_path = path or suppress_path()
    if not file_path.exists():
        return {}
    try:
        data = json.loads(file_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        log.exception("Не удалось прочитать маску ложных тревог")
        return {}
    channels = data.get("channels") if isinstance(data, dict) else None
    if not isinstance(channels, dict):
        return {}
    result: dict[str, list[dict]] = {}
    for key, items in channels.items():
        if isinstance(items, list):
            result[str(key)] = [item for item in items if isinstance(item, dict)]
    return result


def add_mask(channel_key: str, detection: Detection, path: Path | None = None) -> None:
    file_path = path or suppress_path()
    with _LOCK:
        masks = load_masks(file_path)
        items = masks.setdefault(channel_key, [])
        candidate = {
            "kind": detection.kind,
            "x": round(detection.x, 4),
            "y": round(detection.y, 4),
            "w": round(detection.w, 4),
            "h": round(detection.h, 4),
        }
        for item in items:
            if _overlaps(detection, item):
                return
        items.append(candidate)
        masks[channel_key] = items[-40:]
        file_path.parent.mkdir(parents=True, exist_ok=True)
        file_path.write_text(json.dumps({"channels": masks}, ensure_ascii=False, indent=2), encoding="utf-8")


def suppressed(channel_key: str, detection: Detection, path: Path | None = None) -> bool:
    for item in load_masks(path).get(channel_key, []):
        if item.get("kind") and item.get("kind") != detection.kind:
            continue
        if _overlaps(detection, item):
            return True
    return False


def filter_suppressed(channel_key: str, detections: list[Detection], path: Path | None = None) -> list[Detection]:
    return [item for item in detections if not suppressed(channel_key, item, path)]


def _overlaps(detection: Detection, item: dict) -> bool:
    other = Detection(
        kind=str(item.get("kind") or detection.kind),
        confidence=1.0,
        x=float(item.get("x") or 0.0),
        y=float(item.get("y") or 0.0),
        w=float(item.get("w") or 0.0),
        h=float(item.get("h") or 0.0),
    )
    if iou(detection, other) >= 0.30:
        return True
    return other.x <= detection.cx <= other.x + other.w and other.y <= detection.cy <= other.y + other.h
