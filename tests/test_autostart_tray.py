import os
import sys

import pytest

from nvr.app import parse_args
from nvr.autostart import launch_command
from nvr.config import load_settings, save_settings
from nvr.models import AppSettings
from nvr.ui import strings as S


def test_parse_args_tray_flag():
    args = parse_args(["--tray"])
    assert args.tray is True
    assert parse_args([]).tray is False


def test_launch_command_starts_in_tray():
    command = launch_command(start_in_tray=True)
    assert "--tray" in command
    assert command.startswith('"')


def test_settings_persist_autostart_and_tray(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "AppData" / "Roaming"))
    path = tmp_path / "settings.json"
    settings = AppSettings()
    assert settings.autostart is False
    assert settings.close_to_tray is True
    settings.autostart = True
    settings.close_to_tray = False
    save_settings(settings, path)
    loaded = load_settings(path)
    assert loaded.autostart is True
    assert loaded.close_to_tray is False


def test_autostart_registry_roundtrip(monkeypatch):
    if sys.platform != "win32":
        pytest.skip("автозапуск проверяется в Windows")
    import nvr.autostart as autostart

    monkeypatch.setattr(autostart, "VALUE_NAME", "OnvifNvrTestAutostart")
    try:
        autostart.set_enabled(True)
        assert autostart.is_enabled() is True
        autostart.set_enabled(False)
        assert autostart.is_enabled() is False
    finally:
        autostart.set_enabled(False)


def test_tray_menu_is_russian():
    pytest.importorskip("PySide6")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QWidget

    from nvr.ui.tray import TrayController

    app = QApplication.instance() or QApplication([])
    window = QWidget()
    tray = TrayController(window)
    assert tray.action_open.text() == S.TRAY_OPEN
    assert tray.action_record.text() == S.TRAY_RECORD_OFF
    assert tray.action_quit.text() == S.TRAY_QUIT
    tray.set_recording(True)
    assert tray.action_record.text() == S.TRAY_RECORD_ON
    tray.hide()
    window.close()
    assert app is not None


def test_settings_page_has_autostart_controls():
    pytest.importorskip("PySide6")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from nvr.ui.settings_page import SettingsPage

    app = QApplication.instance() or QApplication([])
    page = SettingsPage()
    settings = AppSettings()
    settings.autostart = True
    settings.close_to_tray = True
    page.load(settings)
    assert page.autostart.isChecked()
    assert page.close_to_tray.isChecked()
    assert "Windows" in page.autostart.text()
    page.autostart.setChecked(False)
    page.apply_to(settings)
    assert settings.autostart is False
    page.close()
    assert app is not None


def test_offscreen_close_still_quits_window(qapp, tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "AppData" / "Roaming"))
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from nvr.ui.main_window import MainWindow

    settings = AppSettings()
    settings.auto_connect = False
    settings.close_to_tray = True
    settings.recording.storage_path = str(tmp_path / "archive")
    settings.snapshot_path = str(tmp_path / "snaps")
    window = MainWindow(settings, demo=False)
    window.close()
    assert window._closing is True


@pytest.fixture(scope="module")
def qapp():
    pytest.importorskip("PySide6")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    yield app
