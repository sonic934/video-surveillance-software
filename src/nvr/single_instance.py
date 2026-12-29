"""Один экземпляр приложения: второй запуск поднимает уже открытое окно."""

from __future__ import annotations

import logging
import sys
import time

log = logging.getLogger(__name__)

WINDOW_TITLE = "Видеонаблюдение ONVIF"
_MUTEX_NAME = "Local\\OnvifNvr.SingleInstance"
_mutex_handle = None


def acquire_single_instance() -> bool:
    """True, если этот процесс может продолжить запуск."""
    if sys.platform != "win32":
        return True
    import ctypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    handle = kernel32.CreateMutexW(None, True, _MUTEX_NAME)
    if not handle:
        log.warning("Не удалось создать mutex единственного экземпляра")
        return True
    global _mutex_handle
    _mutex_handle = handle
    already = ctypes.get_last_error() == 183  # ERROR_ALREADY_EXISTS
    if not already:
        return True
    log.info("Приложение уже запущено, повторный экземпляр завершается")
    _activate_existing_window()
    return False


def _activate_existing_window() -> None:
    import ctypes

    user32 = ctypes.windll.user32
    deadline = time.time() + 8.0
    hwnd = 0
    while time.time() < deadline:
        hwnd = user32.FindWindowW(None, WINDOW_TITLE)
        if hwnd:
            break
        time.sleep(0.2)
    if not hwnd:
        log.warning("Окно уже запущенного экземпляра не найдено")
        return
    user32.ShowWindow(hwnd, 9)  # SW_RESTORE
    user32.SetForegroundWindow(hwnd)
