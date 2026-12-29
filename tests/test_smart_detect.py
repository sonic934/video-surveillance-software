from nvr.detect.objects import Detection, kind_for_class, point_in_zones
from nvr.events import append_event, load_events, make_event
from nvr.models import SPLIT_TOP_BOTTOM, Camera, CropRect, RecordingSettings, channel_detect_classes, channel_detect_enabled


def test_class_groups():
    assert kind_for_class(0) == "person"
    assert kind_for_class(2) == "vehicle"
    assert kind_for_class(7) == "vehicle"
    assert kind_for_class(16) is None


def test_zone_filters_center():
    zone = CropRect(0.0, 0.0, 0.5, 1.0)
    assert point_in_zones(0.2, 0.5, [zone])
    assert not point_in_zones(0.8, 0.5, [zone])
    assert point_in_zones(0.8, 0.5, [])


def test_channel_detect_defaults_and_overrides():
    camera = Camera(split_mode=SPLIT_TOP_BOTTOM)
    settings = RecordingSettings(detect_person=True, detect_vehicle=False)
    assert channel_detect_enabled(camera, 0) is True
    assert channel_detect_classes(camera, 1, settings) == {"person"}
    camera.channel_detect_enabled = [True, False]
    camera.channel_detect_person = [False, True]
    camera.channel_detect_vehicle = [True, True]
    assert channel_detect_enabled(camera, 1) is False
    assert channel_detect_classes(camera, 0, settings) == {"vehicle"}


def test_events_roundtrip(tmp_path):
    path = tmp_path / "events.jsonl"
    append_event(make_event("cam", "cam:0", "верх", "person", 0.8), path)
    append_event(make_event("cam", "cam:1", "низ", "vehicle", 0.7), path)
    items = load_events(path)
    assert [item.kind for item in items] == ["person", "vehicle"]
    assert items[0].channel_name == "верх"


def test_detection_center():
    item = Detection("person", 0.9, 0.1, 0.2, 0.2, 0.4)
    assert abs(item.cx - 0.2) < 1e-6
    assert abs(item.cy - 0.4) < 1e-6
