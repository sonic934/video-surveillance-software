"""Дочерние процессы Windows: job object и быстрая остановка ffmpeg."""

from __future__ import annotations

import logging
import subprocess
import sys
import time

log = logging.getLogger(__name__)

_job_handle = None

JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
JobObjectExtendedLimitInformation = 9


def install_kill_on_close_job() -> None:
    """Все дочерние процессы умирают вместе с приложением, даже при снятии в диспетчере."""
    global _job_handle
    if sys.platform != "win32" or _job_handle:
        return
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateJobObjectW.restype = wintypes.HANDLE
        kernel32.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
        handle = kernel32.CreateJobObjectW(None, None)
        if not handle:
            log.warning("Не удалось создать job object")
            return

        class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", ctypes.c_int64),
                ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", wintypes.DWORD),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", wintypes.DWORD),
                ("SchedulingClass", wintypes.DWORD),
            ]

        class IO_COUNTERS(ctypes.Structure):
            _fields_ = [
                ("ReadOperationCount", ctypes.c_uint64),
                ("WriteOperationCount", ctypes.c_uint64),
                ("OtherOperationCount", ctypes.c_uint64),
                ("ReadTransferCount", ctypes.c_uint64),
                ("WriteTransferCount", ctypes.c_uint64),
                ("OtherTransferCount", ctypes.c_uint64),
            ]

        class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION),
                ("IoInfo", IO_COUNTERS),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]

        info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not kernel32.SetInformationJobObject(
            handle,
            JobObjectExtendedLimitInformation,
            ctypes.byref(info),
            ctypes.sizeof(info),
        ):
            kernel32.CloseHandle(handle)
            log.warning("Не удалось настроить job object")
            return
        # Сам процесс в job не помещаем: установщик обновления должен пережить выход программы.
        # Дочерние ffmpeg добавляются отдельно и завершаются, когда закрывается дескриптор job.
        _job_handle = handle
    except Exception:
        log.exception("Job object не установлен")


def assign_child(pid: int) -> None:
    if sys.platform != "win32" or not _job_handle or pid <= 0:
        return
    try:
        import ctypes

        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        PROCESS_SET_QUOTA = 0x0100
        PROCESS_TERMINATE = 0x0001
        handle = kernel32.OpenProcess(PROCESS_SET_QUOTA | PROCESS_TERMINATE, False, pid)
        if not handle:
            return
        kernel32.AssignProcessToJobObject(_job_handle, handle)
        kernel32.CloseHandle(handle)
    except Exception:
        log.exception("Не удалось добавить процесс %s в job object", pid)


def stop_child(proc: subprocess.Popen | None, *, wait_s: float = 1.5) -> None:
    """Просит ffmpeg выйти по 'q', затем завершает процесс. Не ждёт дольше wait_s."""
    if proc is None:
        return
    try:
        if proc.poll() is None and proc.stdin:
            try:
                proc.stdin.write(b"q\n")
                proc.stdin.flush()
            except OSError:
                pass
        deadline = time.time() + max(0.1, wait_s)
        while proc.poll() is None and time.time() < deadline:
            time.sleep(0.05)
        if proc.poll() is None:
            proc.kill()
            try:
                proc.wait(timeout=0.4)
            except subprocess.TimeoutExpired:
                pass
    except OSError:
        log.exception("Не удалось остановить дочерний процесс")
    finally:
        if proc.stdin:
            try:
                proc.stdin.close()
            except OSError:
                pass
