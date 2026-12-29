from pathlib import Path

import cv2
import numpy as np

from nvr.detect.objects import ObjectDetector, find_model, is_night_ir, model_candidates, prepare_detect_frame
from nvr.models import SPLIT_LEFT_RIGHT, Camera


def test_packaged_model_paths_include_internal_models():
    paths = [str(path).replace("\\", "/") for path in model_candidates()]
    assert any(path.endswith("/_internal/models/yolov8n.onnx") or path.endswith("/models/yolov8n.onnx") for path in paths)


def test_night_ir_frame_is_detected_as_person():
    if find_model() is None:
        return
    path = Path(__file__).parent / "fixtures" / "night_ir_people.jpg"
    frame = cv2.imread(str(path))
    assert frame is not None
    assert is_night_ir(frame)
    prepared = prepare_detect_frame(frame)
    assert prepared.ndim == 3
    detector = ObjectDetector()
    assert detector.available
    found = detector.detect(frame, confidence=0.45, classes={"person", "vehicle"})
    assert any(item.kind == "person" for item in found), detector.status_text()
    assert "Модель загружена" in detector.status_text()


def test_left_right_crop_keeps_person_on_left_half():
    if find_model() is None:
        return
    path = Path(__file__).parent / "fixtures" / "night_ir_people.jpg"
    left = cv2.imread(str(path))
    right = np.zeros_like(left)
    combo = np.hstack([left, right])
    camera = Camera(split_mode=SPLIT_LEFT_RIGHT)
    detector = ObjectDetector()
    found = detector.detect(combo, camera.channels()[0].crop, confidence=0.45, classes={"person"})
    assert any(item.kind == "person" for item in found)


def test_live_jpeg_does_not_use_array_truth():
    source = Path(__file__).resolve().parents[1] / "src" / "nvr" / "ui" / "main_window.py"
    text = source.read_text(encoding="utf-8")
    assert 'latest_frame("sub") or stream.latest_frame()' not in text
