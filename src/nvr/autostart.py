"""Автозапуск вместе с Windows: запись в Run текущего пользователя."""

from __future__ import annotations

import logging
import sys
from pathlib import Path

log = logging.getLogger(__name__)

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE_NAME = "OnvifNvr"


def launch_command(start_in_tray: bool = True) -> str:
    """Команда автозапуска. Кавычки нужны из-за пробелов в пути."""
    extra = " --tray" if start_in_tray else ""
    if getattr(sys, "frozen", False):
        return f'"{Path(sys.executable).resolve()}"{extra}'
    run_py = Path(__file__).resolve().parents[2] / "run.py"
    return f'"{Path(sys.executable).resolve()}" "{run_py}"{extra}'


def is_enabled() -> bool:
    if sys.platform != "win32":
        return False
    import winreg

    try:
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_READ)
    except OSError:
        return False
    try:
        value, _kind = winreg.QueryValueEx(key, VALUE_NAME)
    except OSError:
        return False
    finally:
        winreg.CloseKey(key)
    return bool(str(value).strip())


def set_enabled(enabled: bool, start_in_tray: bool = True) -> None:
    """Включает или снимает автозапуск для текущего пользователя. Права администратора не нужны."""
    if sys.platform != "win32":
        log.info("Автозапуск доступен только в Windows")
        return
    import winreg

    key = winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE)
    try:
        if enabled:
            command = launch_command(start_in_tray=start_in_tray)
            winreg.SetValueEx(key, VALUE_NAME, 0, winreg.REG_SZ, command)
            log.info("Автозапуск включён: %s", command)
        else:
            try:
                winreg.DeleteValue(key, VALUE_NAME)
            except FileNotFoundError:
                pass
            log.info("Автозапуск выключен")
    finally:
        winreg.CloseKey(key)


def sync_from_settings(enabled: bool) -> None:
    """Приводит реестр к сохранённой настройке, если путь к программе изменился."""
    if sys.platform != "win32":
        return
    try:
        if enabled:
            set_enabled(True)
        elif is_enabled():
            set_enabled(False)
    except OSError:
        log.exception("Не удалось обновить автозапуск Windows")
