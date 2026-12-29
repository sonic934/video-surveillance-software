from datetime import datetime, timedelta

from nvr.events import DetectEvent, filter_events


def _event(at: datetime, kind: str, channel: str = "cam:0") -> DetectEvent:
    return DetectEvent(
        at=at.isoformat(timespec="seconds"),
        camera_id="cam",
        channel_key=channel,
        channel_name="верх",
        kind=kind,
        confidence=0.8,
    )


def test_filter_events_by_kind_channel_and_range():
    start = datetime(2026, 12, 29, 10, 0, 0)
    events = [
        _event(start + timedelta(minutes=1), "person"),
        _event(start + timedelta(minutes=2), "vehicle"),
        _event(start + timedelta(minutes=3), "motion", "cam:1"),
        _event(start + timedelta(hours=3), "person"),
    ]
    chosen = filter_events(
        events,
        kind="person",
        channel_keys={"cam:0"},
        start=start,
        end=start + timedelta(hours=1),
    )
    assert [item.kind for item in chosen] == ["person"]
    assert chosen[0].channel_key == "cam:0"
