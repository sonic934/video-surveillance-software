from pathlib import Path

from PySide6.QtCore import QCoreApplication, QObject, Signal

from nvr.journal import VisitEvent, append_visit, load_visits
from nvr.notify import AlarmNotifier
from nvr.recorder.storage import format_archive_usage


def test_usage_signal_accepts_archive_larger_than_two_gigabytes():
    app = QCoreApplication.instance() or QCoreApplication([])
    assert app is not None

    class Bridge(QObject):
        usageReady = Signal(object, float)

    seen: list[int] = []
    bridge = Bridge()
    bridge.usageReady.connect(lambda used, _quota: seen.append(int(used)))
    bridge.usageReady.emit(3_000_000_000, 50.0)
    assert seen == [3_000_000_000]
    assert "ГБ" in format_archive_usage(3_000_000_000, 50)


def test_journal_skips_broken_row(tmp_path):
    path = tmp_path / "visits.jsonl"
    append_visit(
        VisitEvent(
            at="2026-12-31T19:11:16",
            camera_id="cam",
            channel_key="cam:0",
            channel_name="верх",
            kind="person",
            direction="появился",
        ),
        path,
    )
    with path.open("a", encoding="utf-8") as handle:
        handle.write('{"at": "2026-12-31T19:11:17", "duration_seconds": "нет", "track_id": "x"}\n')
    items = load_visits(path)
    assert len(items) == 1
    assert items[0].channel_name == "верх"


def test_notify_queue_retries_locked_replace(tmp_path, monkeypatch):
    notifier = AlarmNotifier(root=tmp_path)
    calls = {"n": 0}
    real_replace = __import__("os").replace

    def flaky(src, dst):
        calls["n"] += 1
        if calls["n"] < 3:
            raise PermissionError(32, "файл занят", str(dst))
        return real_replace(src, dst)

    monkeypatch.setattr("nvr.notify.os.replace", flaky)
    notifier._save_items([{"id": "1"}])
    assert calls["n"] == 3
    assert notifier._load_items() == [{"id": "1"}]


def test_release_workflow_publishes_windows_files_only():
    root = Path(__file__).resolve().parents[1]
    release = (root / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    notes = (root / "release_notes.txt").read_text(encoding="utf-8")
    assert "android" not in release.lower()
    assert ".apk" not in release.lower()
    assert "OnvifNvr-Setup-" in release
    assert "portable" in release
    assert ".apk" not in notes.lower()
    assert not (root / ".github" / "workflows" / "android.yml").exists()
