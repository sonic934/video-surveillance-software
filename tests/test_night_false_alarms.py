"""Ночные пустые кадры владельца не должны давать тревогу, человек остаётся видимым."""

from pathlib import Path

import cv2
import numpy as np

from nvr.detect.confirm import AlarmConfirmer
from nvr.detect.objects import Detection, ObjectDetector, class_thresholds, find_model
from nvr.detect.suppress import add_mask, filter_suppressed
from nvr.events import DetectEvent, save_event_snapshot


FIXTURES = Path(__file__).parent / "fixtures"
EMPTY_FRAMES = (
    "night_empty_top_032821.jpg",
    "night_empty_top_032822.jpg",
    "night_empty_bottom.jpg",
)


def test_night_thresholds_keep_person_and_reject_weak_vehicle():
    person, vehicle = class_thresholds(0.45, night=True)
    assert person <= 0.35
    assert vehicle >= 0.45
    day_person, day_vehicle = class_thresholds(0.45, night=False)
    assert day_person == 0.45
    assert day_vehicle == 0.45


def test_empty_night_frames_have_no_detections():
    if find_model() is None:
        return
    detector = ObjectDetector()
    assert detector.available
    for name in EMPTY_FRAMES:
        frame = cv2.imread(str(FIXTURES / name))
        assert frame is not None, name
        found = detector.detect(frame, confidence=0.45, classes={"person", "vehicle"})
        assert found == [], f"{name}: {found}"


def test_night_person_frame_still_detects_person():
    if find_model() is None:
        return
    frame = cv2.imread(str(FIXTURES / "night_ir_people.jpg"))
    detector = ObjectDetector()
    found = detector.detect(frame, confidence=0.45, classes={"person", "vehicle"})
    assert any(item.kind == "person" and item.confidence >= 0.35 for item in found)


def test_static_vehicle_does_not_alarm_and_moving_person_does():
    confirmer = AlarmConfirmer()
    still = Detection("vehicle", 0.62, 0.60, 0.35, 0.08, 0.05)
    mask = np.zeros((90, 160), dtype=np.uint8)
    assert confirmer.update("cam:0", [still], mask, now=10.0) == []
    assert confirmer.update("cam:0", [still], mask, now=11.0) == []

    walker = AlarmConfirmer()
    first = Detection("person", 0.35, 0.20, 0.30, 0.10, 0.30)
    second = Detection("person", 0.36, 0.23, 0.30, 0.10, 0.30)
    assert walker.update("cam:1", [first], mask, now=20.0) == []
    ready = walker.update("cam:1", [second], mask, now=21.0)
    assert len(ready) == 1
    assert ready[0][1].kind == "person"
    # Тот же проход больше не шлёт повторную тревогу.
    third = Detection("person", 0.40, 0.26, 0.31, 0.10, 0.30)
    assert walker.update("cam:1", [third], mask, now=22.0) == []


def test_false_alarm_mask_hides_same_region(tmp_path):
    path = tmp_path / "detect_suppress.json"
    box = Detection("vehicle", 0.33, 0.62, 0.35, 0.07, 0.04)
    add_mask("cam:0", box, path)
    assert filter_suppressed("cam:0", [box], path) == []
    other = Detection("person", 0.80, 0.10, 0.10, 0.10, 0.30)
    assert filter_suppressed("cam:0", [other], path) == [other]


def test_event_snapshot_draws_detection_box(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path / "AppData" / "Roaming"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    frame = np.zeros((80, 120, 3), dtype=np.uint8)
    event = DetectEvent("2026-12-30T03:28:22", "cam", "cam:0", "верх", "person", 0.35, x=0.2, y=0.2, w=0.3, h=0.4)
    saved = save_event_snapshot(event, frame, detections=[Detection("person", 0.35, 0.2, 0.2, 0.3, 0.4)])
    image = cv2.imread(saved.snapshot)
    assert image is not None
    assert int(image.max()) > 0
