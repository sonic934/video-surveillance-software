"""Запуск внешних программ без окна консоли на Windows."""

from __future__ import annotations

import subprocess
import sys
from typing import Any


def hidden_kwargs() -> dict[str, Any]:
    """Флаги, чтобы ffmpeg и другие консольные процессы не открывали окно."""
    if sys.platform != "win32":
        return {}
    startupinfo = subprocess.STARTUPINFO()
    startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startupinfo.wShowWindow = 0  # SW_HIDE
    return {
        "startupinfo": startupinfo,
        "creationflags": subprocess.CREATE_NO_WINDOW,
    }
