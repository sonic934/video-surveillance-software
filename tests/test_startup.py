import logging
import os
from pathlib import Path

from nvr.bootlog import boot_log, setup_logging
from nvr.paths import log_file
from nvr.single_instance import acquire_single_instance


def test_log_file_is_under_logs(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "AppData" / "Roaming"))
    path = log_file()
    assert path.name == "app.log"
    assert path.parent.name == "logs"
    assert tmp_path in path.parents


def test_boot_log_writes_first_line(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "AppData" / "Roaming"))
    boot_log("main: вход")
    text = log_file().read_text(encoding="utf-8")
    assert "main: вход" in text
    setup_logging()
    logging.getLogger("nvr.test").info("после настройки")
    text = log_file().read_text(encoding="utf-8")
    assert "после настройки" in text


def test_single_instance_allows_non_windows(monkeypatch):
    monkeypatch.setattr("sys.platform", "linux")
    assert acquire_single_instance() is True


def test_exception_hook_writes_log(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "AppData" / "Roaming"))
    shown: list[str] = []
    monkeypatch.setattr("nvr.bootlog.show_crash_dialog", lambda details: shown.append(details))
    setup_logging()
    try:
        raise RuntimeError("тестовый сбой")
    except RuntimeError:
        import sys

        sys.excepthook(*sys.exc_info())
    text = log_file().read_text(encoding="utf-8")
    assert "тестовый сбой" in text
    assert "Необработанная ошибка" in text
    assert shown and "тестовый сбой" in shown[0]
    assert "Traceback" in text or "RuntimeError" in text


def test_worker_exception_is_logged_without_dialog(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "AppData" / "Roaming"))
    shown: list[str] = []
    monkeypatch.setattr("nvr.bootlog.show_crash_dialog", lambda details: shown.append(details))
    setup_logging()
    import sys
    import threading

    def boom() -> None:
        try:
            raise OverflowError
        except OverflowError:
            sys.excepthook(*sys.exc_info())

    thread = threading.Thread(target=boom)
    thread.start()
    thread.join(2)
    text = log_file().read_text(encoding="utf-8")
    assert "OverflowError" in text
    assert "boom" in text
    assert shown == []
