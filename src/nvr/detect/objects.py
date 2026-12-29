"""Лёгкая детекция YOLOv8n через OpenCV DNN. Работает на процессоре."""

from __future__ import annotations

import logging
import sys
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from nvr.models import CropRect
from nvr.streams.crop import crop_frame

log = logging.getLogger(__name__)

PERSON_IDS = {0}
VEHICLE_IDS = {1, 2, 3, 5, 7}  # bicycle, car, motorcycle, bus, truck
INPUT_SIZE = 640


@dataclass
class Detection:
    kind: str
    confidence: float
    x: float
    y: float
    w: float
    h: float

    @property
    def cx(self) -> float:
        return self.x + self.w / 2.0

    @property
    def cy(self) -> float:
        return self.y + self.h / 2.0


def model_candidates() -> list[Path]:
    here = Path(__file__).resolve()
    roots = [
        Path(sys.executable).resolve().parent,
        here.parents[3] / "resources" / "models",
        here.parents[2] / "resources" / "models",
        Path.cwd() / "resources" / "models",
    ]
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        roots.insert(0, Path(sys._MEIPASS))
        roots.insert(1, Path(sys.executable).resolve().parent / "models")
    return [root / "yolov8n.onnx" for root in roots]


def find_model() -> Path | None:
    for path in model_candidates():
        if path.is_file() and path.stat().st_size > 1000:
            return path
    return None


def kind_for_class(class_id: int) -> str | None:
    if class_id in PERSON_IDS:
        return "person"
    if class_id in VEHICLE_IDS:
        return "vehicle"
    return None


def point_in_zones(cx: float, cy: float, zones: list[CropRect] | None) -> bool:
    if not zones:
        return True
    for zone in zones:
        rect = zone.clamp() if isinstance(zone, CropRect) else CropRect.from_dict(zone)
        if rect.x <= cx <= rect.x + rect.w and rect.y <= cy <= rect.y + rect.h:
            return True
    return False


class ObjectDetector:
    def __init__(self, model_path: Path | None = None) -> None:
        self.model_path = model_path or find_model()
        self._net = None
        if self.model_path is not None:
            try:
                self._net = cv2.dnn.readNetFromONNX(str(self.model_path))
                self._net.setPreferableBackend(cv2.dnn.DNN_BACKEND_OPENCV)
                self._net.setPreferableTarget(cv2.dnn.DNN_TARGET_CPU)
                log.info("Модель детекции загружена: %s", self.model_path)
            except Exception:
                log.exception("Не удалось загрузить модель детекции")
                self._net = None

    @property
    def available(self) -> bool:
        return self._net is not None

    def detect(
        self,
        frame: np.ndarray,
        crop: CropRect | None = None,
        confidence: float = 0.45,
        classes: set[str] | None = None,
        zones: list[CropRect] | None = None,
    ) -> list[Detection]:
        if self._net is None or frame is None or frame.size == 0:
            return []
        region = crop_frame(frame, crop) if crop is not None else frame
        if region is None or region.size == 0:
            return []
        blob, scale, pad_x, pad_y = _letterbox(region)
        self._net.setInput(blob)
        raw = self._net.forward()
        found = _decode(raw, region.shape[1], region.shape[0], scale, pad_x, pad_y, confidence)
        wanted = classes or {"person", "vehicle"}
        result: list[Detection] = []
        for item in found:
            if item.kind not in wanted:
                continue
            if not point_in_zones(item.cx, item.cy, zones):
                continue
            result.append(item)
        return result


def _letterbox(frame: np.ndarray) -> tuple[np.ndarray, float, float, float]:
    height, width = frame.shape[:2]
    scale = min(INPUT_SIZE / max(width, 1), INPUT_SIZE / max(height, 1))
    new_w = max(1, int(round(width * scale)))
    new_h = max(1, int(round(height * scale)))
    resized = cv2.resize(frame, (new_w, new_h), interpolation=cv2.INTER_LINEAR)
    canvas = np.full((INPUT_SIZE, INPUT_SIZE, 3), 114, dtype=np.uint8)
    pad_x = (INPUT_SIZE - new_w) / 2.0
    pad_y = (INPUT_SIZE - new_h) / 2.0
    x0 = int(round(pad_x - 0.1))
    y0 = int(round(pad_y - 0.1))
    canvas[y0 : y0 + new_h, x0 : x0 + new_w] = resized
    blob = cv2.dnn.blobFromImage(canvas, 1 / 255.0, (INPUT_SIZE, INPUT_SIZE), swapRB=True, crop=False)
    return blob, scale, pad_x, pad_y


def _decode(
    raw: np.ndarray,
    width: int,
    height: int,
    scale: float,
    pad_x: float,
    pad_y: float,
    confidence: float,
) -> list[Detection]:
    data = np.squeeze(raw)
    if data.ndim != 2:
        return []
    if data.shape[0] < data.shape[1] and data.shape[0] <= 84:
        data = data.T
    boxes: list[list[float]] = []
    scores: list[float] = []
    kinds: list[str] = []
    for row in data:
        if row.shape[0] < 6:
            continue
        class_scores = row[4:]
        class_id = int(np.argmax(class_scores))
        score = float(class_scores[class_id])
        kind = kind_for_class(class_id)
        if kind is None or score < confidence:
            continue
        cx, cy, bw, bh = (float(row[0]), float(row[1]), float(row[2]), float(row[3]))
        x = (cx - bw / 2.0 - pad_x) / max(scale, 1e-6)
        y = (cy - bh / 2.0 - pad_y) / max(scale, 1e-6)
        w = bw / max(scale, 1e-6)
        h = bh / max(scale, 1e-6)
        boxes.append([x, y, w, h])
        scores.append(score)
        kinds.append(kind)
    if not boxes:
        return []
    indexes = cv2.dnn.NMSBoxes(boxes, scores, confidence, 0.45)
    result: list[Detection] = []
    for index in np.array(indexes).reshape(-1):
        x, y, w, h = boxes[int(index)]
        result.append(
            Detection(
                kind=kinds[int(index)],
                confidence=scores[int(index)],
                x=max(0.0, x / max(width, 1)),
                y=max(0.0, y / max(height, 1)),
                w=max(0.0, w / max(width, 1)),
                h=max(0.0, h / max(height, 1)),
            )
        )
    return result
