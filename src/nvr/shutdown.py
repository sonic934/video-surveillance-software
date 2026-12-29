"""Быстрое завершение: сторож вызывает os._exit, если обычный выход завис."""

from __future__ import annotations

import os
import threading
import time

_armed = False
_enabled = False


def enable_exit_watchdog() -> None:
    global _enabled
    _enabled = True


def arm_exit_watchdog(seconds: float = 3.0) -> None:
    global _armed
    if not _enabled or _armed:
        return
    _armed = True

    def _boom() -> None:
        time.sleep(max(0.5, seconds))
        os._exit(0)

    threading.Thread(target=_boom, name="exit-watchdog", daemon=True).start()
