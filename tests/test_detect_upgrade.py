"""Трекер, зоны исключения и безопасная миграция настроек детекции."""

from nvr.detect.confirm import map_roi_detection, merge_detections, motion_roi
from nvr.detect.objects import Detection, find_model, model_candidates
from nvr.detect.tracker import IouTracker
from nvr.models import Camera, CropRect, RecordingSettings
import numpy as np


def test_low_score_box_does_not_start_track():
    tracker = IouTracker()
    weak = Detection("person", 0.22, 0.2, 0.2, 0.1, 0.3)
    tracks = tracker.update([weak], high_confidence=0.28)
    assert tracks == []
    strong = Detection("person", 0.70, 0.2, 0.2, 0.1, 0.3)
    tracker.update([strong], high_confidence=0.28)
    continued = tracker.update([weak], high_confidence=0.28)
    assert len(continued) == 1
    assert continued[0].hits == 2


def test_exclusion_and_settings_migration():
    camera = Camera.from_dict({"name": "Двор", "channel_detect_exclude": [[{"x": 0.1, "y": 0.1, "w": 0.2, "h": 0.2}]]})
    assert camera.channel_detect_exclude[0][0].w == 0.2
    settings = RecordingSettings.from_dict({"detect_confidence": 0.45, "mode": "continuous"})
    assert settings.detect_model == "yolov8n"
    assert settings.detect_backend == "cpu"
    assert settings.detect_roi is True
    assert settings.detect_confidence == 0.45


def test_motion_roi_maps_box_back_to_channel():
    mask = np.zeros((90, 160), dtype=np.uint8)
    mask[20:40, 30:70] = 1
    roi = motion_roi(mask)
    assert roi is not None
    mapped = map_roi_detection(Detection("person", 0.8, 0.25, 0.25, 0.5, 0.5), roi)
    assert 0.0 <= mapped.x <= 1.0
    merged = merge_detections([mapped], [mapped])
    assert len(merged) == 1


def test_accurate_model_path_is_optional():
    paths = [str(path).replace("\\", "/") for path in model_candidates("yolov8s")]
    assert any(path.endswith("/yolov8s.onnx") for path in paths)
    # Если файла нет, поиск возвращает быструю модель, а не падает.
    found = find_model("yolov8s")
    assert found is None or found.name in ("yolov8s.onnx", "yolov8n.onnx")
