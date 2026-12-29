from nvr.config import load_settings, save_settings
from nvr.models import AppSettings
from nvr.notify import AlarmNotifier, NotifySettings, send_telegram


def test_notify_tokens_are_encrypted(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path / "AppData" / "Roaming"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    path = tmp_path / "settings.json"
    settings = AppSettings()
    settings.notify = {
        "telegram_enabled": True,
        "telegram_token": "tg-secret-token",
        "telegram_chat_id": "123",
        "vk_token": "vk-secret-token",
        "vk_peer_id": "456",
    }
    save_settings(settings, path)
    raw = path.read_text(encoding="utf-8")
    assert "tg-secret-token" not in raw
    assert "vk-secret-token" not in raw
    loaded = load_settings(path)
    assert loaded.notify["telegram_token"] == "tg-secret-token"
    assert loaded.notify["vk_token"] == "vk-secret-token"


def test_cooldown_and_class_rules():
    notifier = AlarmNotifier()
    settings = NotifySettings(cooldown_seconds=60, notify_person=True, notify_vehicle=False, camera_ids=["cam"])
    assert notifier.allows(settings, "cam", "person")
    assert not notifier.allows(settings, "cam", "person")
    assert not notifier.allows(settings, "cam", "vehicle")
    assert not notifier.allows(settings, "other", "person")


def test_telegram_requires_token():
    try:
        send_telegram("", "1", "тест")
        raised = False
    except ValueError:
        raised = True
    assert raised
