"""Точка входа приложения."""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from PySide6.QtWidgets import QApplication

from nvr import __app_name__
from nvr.config import load_settings, save_settings
from nvr.demo import demo_cameras
from nvr.paths import app_data_dir, default_snapshot_dir, default_storage_dir, log_file
from nvr.ui.main_window import MainWindow
from nvr.ui.styles import APP_QSS


def setup_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=[
            logging.FileHandler(log_file(), encoding="utf-8"),
            logging.StreamHandler(sys.stdout),
        ],
    )


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__app_name__)
    parser.add_argument("--demo", action="store_true", help="Демо-камеры без реального ONVIF")
    parser.add_argument("--config", type=str, default="", help="Путь к файлу настроек")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    setup_logging()
    config_path = Path(args.config) if args.config else None
    settings = load_settings(config_path)
    if not settings.recording.storage_path:
        settings.recording.storage_path = str(default_storage_dir())
    if not settings.snapshot_path:
        settings.snapshot_path = str(default_snapshot_dir())

    if args.demo:
        cache = app_data_dir() / "demo"
        settings.cameras = demo_cameras(cache)
        settings.layout = 4
        settings.recording.mode = "continuous"
        settings.recording.storage_path = str(cache / "archive")
        settings.snapshot_path = str(cache / "snapshots")
        settings.auto_connect = True
        Path(settings.recording.storage_path).mkdir(parents=True, exist_ok=True)
        Path(settings.snapshot_path).mkdir(parents=True, exist_ok=True)

    app = QApplication(sys.argv if argv is None else [sys.argv[0], *argv])
    app.setApplicationName(__app_name__)
    app.setStyleSheet(APP_QSS)
    window = MainWindow(settings, demo=args.demo)
    window.show()
    save_settings(settings, config_path)
    return app.exec()
