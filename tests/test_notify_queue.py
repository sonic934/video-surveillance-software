from datetime import datetime, timedelta

from nvr.bootlog import redact_secrets
from nvr.notify import AlarmNotifier, NotifySettings, delayed_text


def test_redact_telegram_bot_url():
    raw = "url: /bot123456:SECRETTOKEN/sendPhoto failed"
    assert "SECRETTOKEN" not in redact_secrets(raw)
    assert "/bot<redacted>/" in redact_secrets(raw)


def test_delayed_text_marks_old_event():
    created = (datetime.now() - timedelta(minutes=5)).isoformat(timespec="seconds")
    text = delayed_text("Двор: человек", created)
    assert text.startswith("задержано, событие в ")
    fresh = delayed_text("Двор: человек", datetime.now().isoformat(timespec="seconds"))
    assert fresh == "Двор: человек"


def test_failed_telegram_stays_on_disk_and_falls_back_to_vk(tmp_path, monkeypatch):
    sent = {"tg": 0, "vk": 0}

    def boom(*_args, **_kwargs):
        sent["tg"] += 1
        raise RuntimeError("timed out")

    def vk_ok(*_args, **_kwargs):
        sent["vk"] += 1

    monkeypatch.setattr("nvr.notify.send_telegram", boom)
    monkeypatch.setattr("nvr.notify.send_vk", vk_ok)
    notifier = AlarmNotifier(root=tmp_path)
    settings = NotifySettings(
        telegram_enabled=True,
        telegram_token="token",
        telegram_chat_id="1",
        vk_enabled=False,
        vk_token="vk",
        vk_peer_id="2",
    )
    notifier.bind_settings(settings)
    notifier.send(settings, "Двор: человек", b"jpeg", confidence=0.8)
    import time

    time.sleep(0.6)
    notifier.flush_once()
    assert sent["tg"] >= 1
    assert sent["vk"] == 1
    assert notifier.pending_count() == 1
    assert notifier.telegram_status == "нет связи"

    monkeypatch.setattr("nvr.notify.send_telegram", lambda *_a, **_k: None)
    items = notifier._load_items()
    items[0]["next_try"] = 0
    items[0]["created_at"] = (datetime.now() - timedelta(minutes=3)).isoformat(timespec="seconds")
    notifier._save_items(items)
    notifier.flush_once()
    assert notifier.pending_count() == 0


def test_long_backlog_collapses_to_summary(tmp_path, monkeypatch):
    messages = []

    def capture(token, chat_id, text, jpeg=None, proxy=""):
        messages.append((text, jpeg is not None))

    monkeypatch.setattr("nvr.notify.send_telegram", capture)
    notifier = AlarmNotifier(root=tmp_path)
    settings = NotifySettings(telegram_enabled=True, telegram_token="token", telegram_chat_id="1")
    notifier.bind_settings(settings)
    for index in range(4):
        notifier.send(settings, f"событие {index}", b"jpeg", confidence=0.1 * index)
    import time

    time.sleep(0.6)
    notifier.flush_once()
    assert messages
    assert messages[0][0].startswith("задержано, событий 4")
    assert sum(1 for _text, has_jpeg in messages if has_jpeg) == 3
    assert notifier.pending_count() == 0
