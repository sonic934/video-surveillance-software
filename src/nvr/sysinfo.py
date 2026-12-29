"""Загрузка ЦП, ОЗУ процесса и свободное место на диске."""

from __future__ import annotations

import logging
import shutil
import sys
import time
from pathlib import Path

log = logging.getLogger(__name__)

_last_cpu = None
_last_wall = None
_ram_error_logged = False


def apply_process_priority(enabled: bool) -> None:
    """Необязательный AboveNormal на Windows. На других системах ничего не делает."""
    if sys.platform != "win32":
        return
    try:
        import ctypes

        above_normal = 0x00008000  # ABOVE_NORMAL_PRIORITY_CLASS, не HIGH_PRIORITY_CLASS
        normal = 0x00000020
        handle = ctypes.windll.kernel32.GetCurrentProcess()
        ctypes.windll.kernel32.SetPriorityClass(handle, above_normal if enabled else normal)
    except Exception:
        log.exception("Не удалось изменить приоритет процесса")


def process_ram_mb() -> float:
    """Рабочий набор текущего процесса, в мегабайтах."""
    if sys.platform == "win32":
        try:
            return _ram_windows()
        except Exception:
            global _ram_error_logged
            if not _ram_error_logged:
                log.exception("Не удалось прочитать ОЗУ процесса")
                _ram_error_logged = True
            return 0.0
    try:
        with open("/proc/self/status", encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("VmRSS:"):
                    kb = float(line.split()[1])
                    return kb / 1024.0
    except OSError:
        pass
    return 0.0


def _ram_windows() -> float:
    import ctypes
    from ctypes import wintypes

    class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD),
            ("PageFaultCount", wintypes.DWORD),
            ("PeakWorkingSetSize", ctypes.c_size_t),
            ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t),
            ("PeakPagefileUsage", ctypes.c_size_t),
        ]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kernel32.GetCurrentProcess.argtypes = []

    getter = getattr(kernel32, "K32GetProcessMemoryInfo", None)
    if getter is None:
        psapi = ctypes.WinDLL("psapi", use_last_error=True)
        getter = psapi.GetProcessMemoryInfo
    getter.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESS_MEMORY_COUNTERS), wintypes.DWORD]
    getter.restype = wintypes.BOOL

    counters = PROCESS_MEMORY_COUNTERS()
    counters.cb = ctypes.sizeof(PROCESS_MEMORY_COUNTERS)
    handle = kernel32.GetCurrentProcess()
    if not getter(handle, ctypes.byref(counters), counters.cb):
        raise OSError(ctypes.get_last_error(), "GetProcessMemoryInfo")
    return float(counters.WorkingSetSize) / (1024 * 1024)


def cpu_percent() -> float:
    global _last_cpu, _last_wall
    if sys.platform == "win32":
        return _cpu_windows()
    try:
        with open("/proc/stat", encoding="utf-8") as fh:
            parts = fh.readline().split()
        values = [float(x) for x in parts[1:]]
        idle = values[3] + (values[4] if len(values) > 4 else 0)
        total = sum(values)
    except OSError:
        return 0.0
    now = time.time()
    if _last_cpu is None:
        _last_cpu = (idle, total)
        _last_wall = now
        return 0.0
    idle0, total0 = _last_cpu
    _last_cpu = (idle, total)
    dt = total - total0
    if dt <= 0:
        return 0.0
    busy = 1.0 - ((idle - idle0) / dt)
    return max(0.0, min(100.0, busy * 100.0))


_win_last = None


def _cpu_windows() -> float:
    global _win_last
    try:
        import ctypes
        from ctypes import wintypes

        idle = wintypes.FILETIME()
        kernel = wintypes.FILETIME()
        user = wintypes.FILETIME()
        ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user))

        def to_int(ft):
            return (ft.dwHighDateTime << 32) | ft.dwLowDateTime

        sample = (to_int(idle), to_int(kernel), to_int(user))
    except Exception:
        return 0.0
    global_last = _win_last
    _win_last = sample
    if global_last is None:
        return 0.0
    idle_d = sample[0] - global_last[0]
    kernel_d = sample[1] - global_last[1]
    user_d = sample[2] - global_last[2]
    total = kernel_d + user_d
    if total <= 0:
        return 0.0
    busy = total - idle_d
    return max(0.0, min(100.0, busy * 100.0 / total))


def disk_free_gb(path: str | Path) -> float:
    target = Path(path) if path else Path.home()
    try:
        target.mkdir(parents=True, exist_ok=True)
        return shutil.disk_usage(target).free / (1024 ** 3)
    except OSError:
        try:
            return shutil.disk_usage(Path.home()).free / (1024 ** 3)
        except OSError:
            return 0.0
