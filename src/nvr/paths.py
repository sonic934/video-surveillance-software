"""Пути к данным приложения."""

from __future__ import annotations

import os
import sys
from pathlib import Path


def app_data_dir() -> Path:
    """Каталог настроек. Для onefile это %APPDATA%\\OnvifNvr, не временная папка распаковки."""
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        path = Path(base) / "OnvifNvr"
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
        path = Path(base) / "onvif-nvr"
    path.mkdir(parents=True, exist_ok=True)
    return path


def default_storage_dir() -> Path:
    if sys.platform == "win32":
        videos = Path.home() / "Videos" / "OnvifNvr"
    else:
        videos = Path.home() / "Videos" / "onvif-nvr"
    videos.mkdir(parents=True, exist_ok=True)
    return videos


def default_snapshot_dir() -> Path:
    if sys.platform == "win32":
        path = Path.home() / "Pictures" / "OnvifNvr"
    else:
        path = Path.home() / "Pictures" / "onvif-nvr"
    path.mkdir(parents=True, exist_ok=True)
    return path


def log_dir() -> Path:
    path = app_data_dir() / "logs"
    path.mkdir(parents=True, exist_ok=True)
    return path


def log_file() -> Path:
    """Журнал с первой строки запуска: %APPDATA%\\OnvifNvr\\logs\\app.log."""
    return log_dir() / "app.log"
