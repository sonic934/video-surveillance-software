"""Точка входа приложения."""

from __future__ import annotations

import argparse
import logging
import os
import sys
from copy import deepcopy
from pathlib import Path

from nvr import __app_name__
from nvr.bootlog import boot_log, setup_logging, show_crash_dialog
from nvr.paths import app_data_dir, default_snapshot_dir, default_storage_dir
from nvr.shutdown import enable_exit_watchdog
from nvr.single_instance import acquire_single_instance, release_single_instance
from nvr.winjob import install_kill_on_close_job

log = logging.getLogger(__name__)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__app_name__)
    parser.add_argument("--demo", action="store_true", help="Демо-камеры без реального ONVIF")
    parser.add_argument("--config", type=str, default="", help="Путь к файлу настроек")
    parser.add_argument("--tray", action="store_true", help="Запуск сразу в области уведомлений")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) >= 3 and args[0] == "--relaunch-after":
        boot_log("main: перезапуск после обновления")
        setup_logging()
        from nvr.update import wait_and_relaunch

        return wait_and_relaunch(int(args[1]), int(args[2]))
    boot_log("main: вход")
    setup_logging()
    log.info("Старт pid=%s frozen=%s exe=%s", os.getpid(), getattr(sys, "frozen", False), sys.executable)
    try:
        from nvr.update import cleanup_replaced_executable

        cleanup_replaced_executable()
    except Exception:
        log.exception("Не удалось убрать файл предыдущей версии")
    try:
        return _run(argv)
    except Exception:
        log.exception("Сбой запуска")
        show_crash_dialog(logging.Formatter().formatException(sys.exc_info()))
        return 1


def _run(argv: list[str] | None) -> int:
    args = parse_args(argv)
    if not acquire_single_instance():
        return 0
    install_kill_on_close_job()
    enable_exit_watchdog()

    from PySide6.QtWidgets import QApplication

    from nvr.autostart import sync_from_settings
    from nvr.config import load_settings, save_settings
    from nvr.demo import demo_cameras
    from nvr.ui.login_dialog import LoginDialog
    from nvr.ui.main_window import MainWindow
    from nvr.ui.theme import install_calendar_arrows, stylesheet
    from nvr.ui.tray import app_icon
    from nvr.users import auth_enabled

    log.info("Настройки и интерфейс загружаются")
    config_path = Path(args.config) if args.config else None
    settings = load_settings(config_path)
    if not settings.recording.storage_path:
        settings.recording.storage_path = str(default_storage_dir())
    if not settings.snapshot_path:
        settings.snapshot_path = str(default_snapshot_dir())
    # Demo cameras are never part of the user's saved list.
    settings.cameras = [camera for camera in settings.cameras if camera.host != "demo"]

    runtime = settings
    if args.demo:
        cache = app_data_dir() / "demo"
        runtime = deepcopy(settings)
        runtime.cameras = demo_cameras(cache)
        runtime.layout = 4
        runtime.recording.mode = "continuous"
        runtime.recording.storage_path = str(cache / "archive")
        runtime.snapshot_path = str(cache / "snapshots")
        runtime.auto_connect = True
        Path(runtime.recording.storage_path).mkdir(parents=True, exist_ok=True)
        Path(runtime.snapshot_path).mkdir(parents=True, exist_ok=True)

    if not args.demo:
        sync_from_settings(settings.autostart)

    app = QApplication(sys.argv if argv is None else [sys.argv[0], *argv])
    app.setApplicationName(__app_name__)
    icon = app_icon()
    if not icon.isNull():
        app.setWindowIcon(icon)
    app.setStyleSheet(stylesheet())
    install_calendar_arrows(app)
    window = MainWindow(runtime, demo=args.demo)
    window.start_in_tray = bool(args.tray)
    if auth_enabled() and not args.demo:
        if args.tray and window._tray_ready():
            window.start_runtime()
            window.locked = True
            window.hide_to_tray()
            log.info("Запуск в области уведомлений, окно заблокировано")
        else:
            dialog = LoginDialog()
            if dialog.exec() != dialog.DialogCode.Accepted or dialog.user is None:
                log.info("Вход отменён")
                release_single_instance()
                return 0
            window.set_user(dialog.user)
            window.show()
            window.raise_()
            window.activateWindow()
            log.info("Главное окно показано")
            window.start_runtime()
    elif args.tray and window._tray_ready():
        window.start_runtime()
        window.hide_to_tray()
        log.info("Запуск в области уведомлений")
    else:
        window.show()
        window.raise_()
        window.activateWindow()
        log.info("Главное окно показано")
        window.start_runtime()
    window.schedule_journal_backfill()
    window.schedule_startup_update_check()
    if not args.demo:
        save_settings(settings, config_path)
    code = app.exec()
    release_single_instance()
    os._exit(code if isinstance(code, int) else 0)
