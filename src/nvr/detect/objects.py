"""Лёгкая детекция YOLOv8n через OpenCV DNN. Работает на процессоре."""

from __future__ import annotations

import hashlib
import logging
import sys
import threading
import time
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


MODEL_FILES = {
    "yolov8n": "yolov8n.onnx",
    "yolov8s": "yolov8s.onnx",
}
MODEL_URLS = {
    "yolov8n": "https://github.com/ultralytics/assets/releases/download/v8.4.0/yolov8n.onnx",
    "yolov8s": "https://github.com/ultralytics/assets/releases/download/v8.4.0/yolov8s.onnx",
}
MODEL_MIN_BYTES = {
    "yolov8n": 5_000_000,
    "yolov8s": 20_000_000,
}
MODEL_SHA256 = {
    "yolov8n": "b2bc52f40e8e1c532427d5bde3575a5d5b571b739fab2c6df443733ed1589cbd",
    "yolov8s": "111b9b7df6f1256ec4fa9c9258f10bd824a48da75f7bc575d2f2634c2171ebf7",
}
_HASH_CACHE: dict[tuple[str, int, int], bool] = {}


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def model_hash_ok(path: Path, model_name: str) -> bool:
    expected = MODEL_SHA256.get(model_name)
    if not expected:
        return True
    try:
        stat = path.stat()
    except OSError:
        return False
    key = (str(path), int(stat.st_mtime), int(stat.st_size))
    cached = _HASH_CACHE.get(key)
    if cached is not None:
        return cached
    ok = file_sha256(path) == expected
    if not ok:
        log.warning("Модель %s не совпала с ожидаемой контрольной суммой: %s", model_name, path)
    _HASH_CACHE[key] = ok
    return ok


def user_model_dir() -> Path:
    from nvr.paths import app_data_dir

    path = app_data_dir() / "models"
    path.mkdir(parents=True, exist_ok=True)
    return path


def model_candidates(model_name: str = "yolov8n") -> list[Path]:
    filename = MODEL_FILES.get(model_name, MODEL_FILES["yolov8n"])
    here = Path(__file__).resolve()
    exe_dir = Path(sys.executable).resolve().parent
    roots = [
        user_model_dir(),
        exe_dir / "models",
        exe_dir / "_internal" / "models",
        exe_dir,
        here.parents[3] / "resources" / "models",
        here.parents[2] / "resources" / "models",
        Path.cwd() / "resources" / "models",
        Path.cwd() / "models",
    ]
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        meipass = Path(sys._MEIPASS)
        roots.insert(0, meipass / "models")
        roots.insert(1, meipass)
    found: list[Path] = []
    for root in roots:
        path = root / filename
        if path not in found:
            found.append(path)
    return found


def load_onnx_net(path: Path):
    """Читает ONNX из байтов: OpenCV на Windows не открывает путь с кириллицей."""
    data = path.read_bytes()
    if len(data) < 1000:
        raise ValueError(f"файл модели слишком короткий: {path}")
    buffer = np.frombuffer(data, dtype=np.uint8)
    return cv2.dnn.readNetFromONNX(buffer)


def find_model_file(model_name: str = "yolov8n") -> Path | None:
    minimum = MODEL_MIN_BYTES.get(model_name, 1000)
    for path in model_candidates(model_name):
        if path.is_file() and path.stat().st_size > minimum and model_hash_ok(path, model_name):
            return path
    return None


def find_model(model_name: str = "yolov8n") -> Path | None:
    found = find_model_file(model_name)
    if found is not None:
        return found
    if model_name != "yolov8n":
        log.warning("Модель %s не найдена, остаётся yolov8n", model_name)
        return find_model("yolov8n")
    log.warning("Модель детекции yolov8n.onnx не найдена. Проверены: %s", "; ".join(str(p) for p in model_candidates()))
    return None


def download_model(model_name: str, progress=None) -> Path:
    """Скачивает ONNX в каталог данных пользователя. progress(done, total) необязателен."""
    import requests

    if model_name not in MODEL_URLS:
        raise ValueError(f"неизвестная модель {model_name}")
    existing = find_model_file(model_name)
    if existing is not None:
        return existing
    dest = user_model_dir() / MODEL_FILES[model_name]
    tmp = dest.with_suffix(".part")
    url = MODEL_URLS[model_name]
    log.info("Скачиваю модель %s", model_name)
    with requests.get(url, stream=True, timeout=(8, 60)) as response:
        response.raise_for_status()
        total = int(response.headers.get("Content-Length") or 0)
        done = 0
        with tmp.open("wb") as handle:
            for chunk in response.iter_content(chunk_size=1024 * 256):
                if not chunk:
                    continue
                handle.write(chunk)
                done += len(chunk)
                if progress is not None:
                    progress(done, total)
    if tmp.stat().st_size < MODEL_MIN_BYTES.get(model_name, 1000):
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"файл модели {model_name} слишком короткий")
    expected = MODEL_SHA256.get(model_name)
    if expected and file_sha256(tmp) != expected:
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"контрольная сумма модели {model_name} не совпала")
    tmp.replace(dest)
    log.info("Модель %s сохранена: %s", model_name, dest)
    return dest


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
        # Зона почти на весь кадр — это значение по умолчанию, а не узкая область.
        if rect.w >= 0.98 and rect.h >= 0.98:
            return True
        if rect.x <= cx <= rect.x + rect.w and rect.y <= cy <= rect.y + rect.h:
            return True
    return False


class ObjectDetector:
    def __init__(self, model_path: Path | None = None, model_name: str = "yolov8n", backend: str = "cpu") -> None:
        self.model_name = model_name if model_name in MODEL_FILES else "yolov8n"
        exact = model_path or find_model_file(self.model_name)
        if exact is None and self.model_name != "yolov8n":
            log.warning("Модель %s не найдена, остаётся yolov8n", self.model_name)
            self.model_name = "yolov8n"
            exact = find_model("yolov8n")
        elif exact is None:
            exact = find_model("yolov8n")
        self.model_path = exact
        self.backend = "cpu"
        self._net = None
        # cv2.dnn.Net хранит общие буферы графа: setInput и forward нельзя вызывать из двух потоков.
        self._infer_lock = threading.Lock()
        self.load_error = ""
        self.last_infer_at = 0.0
        self.last_infer_ms = 0.0
        self.last_detections = 0
        self.infer_count = 0
        self.person_count = 0
        if self.model_path is None:
            self.load_error = "файл не найден"
            log.warning("Детектор людей и транспорта не запущен: модель не найдена")
        if self.model_path is not None:
            try:
                self._net = load_onnx_net(self.model_path)
                self.backend = _apply_backend(self._net, backend)
                log.info("Модель детекции загружена: %s, ускорение %s", self.model_path, self.backend)
            except Exception as exc:
                self.load_error = f"{type(exc).__name__}: {exc}"
                log.exception("Не удалось загрузить модель детекции %s: %s", self.model_path, self.load_error)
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
        exclude: list[CropRect] | None = None,
        min_size: float = 0.0,
        include_low: bool = False,
        person_confidence: float | None = None,
        vehicle_confidence: float | None = None,
    ) -> list[Detection]:
        if self._net is None or frame is None or frame.size == 0:
            return []
        region = crop_frame(frame, crop) if crop is not None else frame
        if region is None or region.size == 0:
            return []
        region = prepare_detect_frame(region)
        night = is_night_ir(region)
        night_person, night_vehicle = class_thresholds(confidence, night)
        person_confidence = night_person if person_confidence is None else float(person_confidence)
        vehicle_confidence = night_vehicle if vehicle_confidence is None else float(vehicle_confidence)
        if night:
            person_confidence = min(person_confidence, 0.28) if person_confidence >= 0.28 else person_confidence
            vehicle_confidence = max(vehicle_confidence, 0.45)
        started = time.time()
        blob, scale, pad_x, pad_y = _letterbox(region)
        if blob.shape != (1, 3, INPUT_SIZE, INPUT_SIZE):
            log.error("Неверный размер входа детектора: %s", blob.shape)
            return []
        try:
            with self._infer_lock:
                if self._net is None:
                    return []
                self._net.setInput(blob)
                raw = self._net.forward()
                # Выход сети может указывать на внутренний буфер. Копия нужна до следующего forward.
                raw = np.array(raw, copy=True)
        except Exception:
            log.exception("Детекция кадра не удалась")
            return []
        found = _decode(
            raw,
            region.shape[1],
            region.shape[0],
            scale,
            pad_x,
            pad_y,
            min(person_confidence, vehicle_confidence),
        )
        elapsed_ms = (time.time() - started) * 1000.0
        wanted = classes or {"person", "vehicle"}
        result: list[Detection] = []
        for item in found:
            if item.kind not in wanted:
                continue
            limit = person_confidence if item.kind == "person" else vehicle_confidence
            floor = 0.18 if include_low else limit
            if item.confidence < floor or not sane_detection(item):
                continue
            if item.w * item.h < max(0.0, float(min_size or 0.0)):
                continue
            if not point_in_zones(item.cx, item.cy, zones):
                continue
            if point_in_zones(item.cx, item.cy, exclude) and exclude:
                continue
            result.append(item)
        with self._infer_lock:
            self.last_infer_at = started
            self.last_infer_ms = elapsed_ms
            self.infer_count += 1
            self.last_detections = len(result)
            self.person_count += sum(1 for item in result if item.kind == "person")
            infer_count = self.infer_count
            last_ms = self.last_infer_ms
            last_found = self.last_detections
        if infer_count == 1 or infer_count % 30 == 0:
            log.info(
                "Детекция: кадров %s, последний проход %.0f мс, найдено %s, ночь/ИК %s",
                infer_count,
                last_ms,
                last_found,
                night,
            )
        return result

    def status_text(self) -> str:
        if not self.available:
            where = str(self.model_path) if self.model_path else "файл не найден"
            detail = self.load_error or "причина неизвестна"
            return f"Модель не загружена ({where}): {detail}"
        if not self.last_infer_at:
            return f"Модель загружена: {self.model_path}. Проверок ещё не было."
        stamp = __import__("datetime").datetime.fromtimestamp(self.last_infer_at).strftime("%H:%M:%S")
        return (
            f"Модель загружена. Последняя проверка {stamp}, {self.last_infer_ms:.0f} мс, "
            f"найдено {self.last_detections}, людей всего {self.person_count}."
        )


def _apply_backend(net, requested: str) -> str:
    requested = (requested or "cpu").lower()
    if requested in ("opencl", "auto"):
        try:
            net.setPreferableBackend(cv2.dnn.DNN_BACKEND_OPENCV)
            net.setPreferableTarget(cv2.dnn.DNN_TARGET_OPENCL)
            blob = np.zeros((1, 3, INPUT_SIZE, INPUT_SIZE), dtype=np.float32)
            net.setInput(blob)
            net.forward()
            return "opencl"
        except Exception:
            log.info("OpenCL для детекции недоступен, остаётся процессор")
    net.setPreferableBackend(cv2.dnn.DNN_BACKEND_OPENCV)
    net.setPreferableTarget(cv2.dnn.DNN_TARGET_CPU)
    return "cpu"


def benchmark_detector(model_name: str = "yolov8n", backend: str = "cpu", repeats: int = 3) -> dict:
    detector = ObjectDetector(model_name=model_name, backend=backend)
    if not detector.available:
        return {"model": model_name, "backend": backend, "ok": False, "ms": 0.0, "error": detector.load_error}
    frame = np.full((360, 640, 3), 40, dtype=np.uint8)
    started = time.time()
    for _ in range(max(1, repeats)):
        detector.detect(frame, confidence=0.45)
    elapsed = (time.time() - started) * 1000.0 / max(1, repeats)
    return {"model": model_name, "backend": detector.backend, "ok": True, "ms": elapsed, "error": ""}


def recommend_model(cpu_budget_ms: float = 180.0) -> str:
    """YOLOv8s точнее, но на слабом процессоре оставляем YOLOv8n."""
    fast = benchmark_detector("yolov8n", "cpu", repeats=2)
    if find_model_file("yolov8s") is None:
        return "yolov8n"
    accurate = benchmark_detector("yolov8s", "cpu", repeats=2)
    if accurate.get("ok") and float(accurate.get("ms") or 9999) <= cpu_budget_ms:
        return "yolov8s"
    if fast.get("ok"):
        return "yolov8n"
    return "yolov8n"


def class_thresholds(confidence: float, night: bool) -> tuple[float, float]:
    """Ночью порог человека остаётся низким, порог транспорта не опускается."""
    confidence = float(confidence)
    person = min(confidence, 0.28) if night else confidence
    vehicle = max(confidence, 0.45) if night else confidence
    return person, vehicle


def sane_detection(item: Detection) -> bool:
    area = item.w * item.h
    if area < 0.0008 or area > 0.85:
        return False
    aspect = item.w / max(item.h, 1e-6)
    if item.kind == "person" and not 0.15 <= aspect <= 1.20:
        return False
    if item.kind == "vehicle" and not 0.45 <= aspect <= 4.5:
        return False
    return True


def is_night_ir(frame: np.ndarray) -> bool:
    if frame is None or frame.size == 0:
        return False
    if frame.ndim == 2:
        return True
    sample = frame[::8, ::8]
    if sample.ndim != 3 or sample.shape[2] < 3:
        return True
    b, g, r = sample[:, :, 0].astype(np.int16), sample[:, :, 1].astype(np.int16), sample[:, :, 2].astype(np.int16)
    spread = np.mean(np.abs(r - g) + np.abs(g - b) + np.abs(r - b))
    return float(spread) < 12.0


def prepare_detect_frame(frame: np.ndarray) -> np.ndarray:
    """Ночной ИК-кадр почти серый: поднимаем контраст и делаем три канала для YOLO."""
    if frame.ndim == 2:
        frame = cv2.cvtColor(frame, cv2.COLOR_GRAY2BGR)
    elif frame.shape[2] == 4:
        frame = cv2.cvtColor(frame, cv2.COLOR_BGRA2BGR)
    if not is_night_ir(frame):
        return frame
    lab = cv2.cvtColor(frame, cv2.COLOR_BGR2LAB)
    light, a, b = cv2.split(lab)
    light = cv2.createCLAHE(clipLimit=2.5, tileGridSize=(8, 8)).apply(light)
    return cv2.cvtColor(cv2.merge((light, a, b)), cv2.COLOR_LAB2BGR)


def draw_detections(frame: np.ndarray, detections: list[Detection]) -> np.ndarray:
    canvas = prepare_detect_frame(frame).copy() if frame.ndim == 2 else frame.copy()
    height, width = canvas.shape[:2]
    for item in detections:
        x1 = int(item.x * width)
        y1 = int(item.y * height)
        x2 = int((item.x + item.w) * width)
        y2 = int((item.y + item.h) * height)
        color = (40, 180, 40) if item.kind == "person" else (40, 140, 220)
        cv2.rectangle(canvas, (x1, y1), (x2, y2), color, 2)
        label = "человек" if item.kind == "person" else "транспорт"
        cv2.putText(canvas, f"{label} {item.confidence:.2f}", (x1, max(16, y1 - 6)), cv2.FONT_HERSHEY_SIMPLEX, 0.5, color, 1)
    return canvas


def _letterbox(frame: np.ndarray) -> tuple[np.ndarray, float, float, float]:
    if frame.ndim == 2:
        frame = cv2.cvtColor(frame, cv2.COLOR_GRAY2BGR)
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
