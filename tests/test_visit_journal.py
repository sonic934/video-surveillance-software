from datetime import datetime

from nvr.detect.crossing import CrossingDetector, direction_label
from nvr.detect.objects import Detection
from nvr.detect.tracker import IouTracker
from nvr.journal import VisitEvent, append_visit, daily_counts, export_csv, export_html, filter_visits, load_visits
from nvr.models import SPLIT_LEFT_RIGHT, Camera, VisitLine, channel_visit_line


def test_tracker_keeps_same_person():
    tracker = IouTracker()
    first = tracker.update([Detection("person", 0.9, 0.10, 0.40, 0.10, 0.20)])
    second = tracker.update([Detection("person", 0.8, 0.12, 0.42, 0.10, 0.20)])
    assert first[0].track_id == second[0].track_id
    assert second[0].hits == 2


def test_line_crossing_direction():
    tracker = IouTracker()
    crossing = CrossingDetector()
    line = VisitLine(0.1, 0.5, 0.9, 0.5, inside_positive=True)
    found = []
    for step, y in enumerate((0.20, 0.26, 0.32, 0.38, 0.44, 0.50)):
        tracks = tracker.update([Detection("person", 0.9, 0.40, y, 0.10, 0.20)])
        found = crossing.update(tracks, line=line, zone=None, now=float(step)) or found
    assert found and found[0].direction in {"вошёл", "вышел"}
    assert direction_label("vehicle", True) == "заехал"
    assert direction_label("person", False) == "вышел"


def test_journal_filter_and_export(tmp_path):
    path = tmp_path / "visits.jsonl"
    append_visit(
        VisitEvent("2026-12-30T01:35:17", "cam", "cam:0", "IP-Camera / лево", "person", "вошёл", 0.8),
        path,
    )
    append_visit(
        VisitEvent("2026-12-30T01:40:00", "cam", "cam:1", "IP-Camera / право", "vehicle", "заехал", 0.7),
        path,
    )
    items = load_visits(path)
    left = filter_visits(items, kind="person", direction="вошёл", channel_keys={"cam:0"})
    assert len(left) == 1
    csv_path = tmp_path / "журнал.csv"
    html_path = tmp_path / "журнал.html"
    export_csv(left, csv_path)
    export_html(left, html_path)
    assert "вошёл" in csv_path.read_text(encoding="utf-8-sig")
    assert "IP-Camera / лево" in html_path.read_text(encoding="utf-8")
    counts = daily_counts(items, datetime(2026, 12, 30))
    assert counts["вошёл"] == 1
    assert counts["заехал"] == 1


def test_visit_line_saved_on_left_channel():
    camera = Camera(split_mode=SPLIT_LEFT_RIGHT)
    camera.channel_visit_enabled = [True, False]
    camera.channel_visit_lines = [VisitLine(0.2, 0.1, 0.2, 0.9), VisitLine()]
    line = channel_visit_line(camera, 0)
    assert line is not None and line.valid()
    assert channel_visit_line(camera, 1) is None
