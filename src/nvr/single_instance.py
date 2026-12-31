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
    # После обновления рядом лежит OnvifNvr.exe.old, а старый процесс ещё выходит.
    # В этом случае ждём mutex, иначе новая версия сразу завершится.
    retry_until = time.time() + (15.0 if _previous_exe_still_exiting() else 0.0)
    while True:
        handle = kernel32.CreateMutexW(None, True, _MUTEX_NAME)
        if not handle:
            log.warning("Не удалось создать mutex единственного экземпляра")
            return True
        already = ctypes.get_last_error() == 183  # ERROR_ALREADY_EXISTS
        if not already:
            global _mutex_handle
            _mutex_handle = handle
            return True
        kernel32.CloseHandle(handle)
        if time.time() >= retry_until:
            break
        time.sleep(0.2)
    log.info("Приложение уже запущено, повторный экземпляр завершается")
    _activate_existing_window()
    return False


def release_single_instance() -> None:
    """Отпускает mutex до запуска новой версии после обновления."""
    global _mutex_handle
    if sys.platform != "win32" or not _mutex_handle:
        return
    import ctypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.ReleaseMutex(_mutex_handle)
    kernel32.CloseHandle(_mutex_handle)
    _mutex_handle = None
    log.info("Mutex единственного экземпляра освобождён перед перезапуском")


def _previous_exe_still_exiting() -> bool:
    if not getattr(sys, "frozen", False):
        return False
    from pathlib import Path

    exe = Path(sys.executable)
    return exe.with_name(exe.name + ".old").exists()


def _activate_existing_window() -> None:
    import ctypes

    user32 = ctypes.windll.user32
    deadline = time.time() + 2.0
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
