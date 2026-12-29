"""Сон Windows и пробуждение: запись не должна замирать вместе с ПК."""

from __future__ import annotations

import logging
import sys
import time

log = logging.getLogger(__name__)

ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001
ES_AWAYMODE_REQUIRED = 0x00000040

# Если стенные часы ушли вперёд сильнее монотонных, ПК спал или гибернировал.
RESUME_JUMP_SECONDS = 8.0

_sleep_blocked = False


def prevent_sleep(enable: bool) -> None:
    """Пока идёт запись, Windows не уходит в сон по таймеру питания."""
    global _sleep_blocked
    if sys.platform != "win32":
        _sleep_blocked = bool(enable)
        return
    try:
        import ctypes

        flags = ES_CONTINUOUS
        if enable:
            flags |= ES_SYSTEM_REQUIRED | ES_AWAYMODE_REQUIRED
        ctypes.windll.kernel32.SetThreadExecutionState(flags)
        if enable and not _sleep_blocked:
            log.info("Сон Windows отключён, пока идёт запись")
        if not enable and _sleep_blocked:
            log.info("Обычный режим питания Windows восстановлен")
        _sleep_blocked = bool(enable)
    except Exception:
        log.exception("Не удалось изменить режим сна Windows")


def sleep_is_blocked() -> bool:
    return _sleep_blocked


class ResumeDetector:
    """Ловит сон, гибернацию и скачок системных часов."""

    def __init__(self) -> None:
        self._wall = time.time()
        self._mono = time.monotonic()

    def poll(self, jump_seconds: float = RESUME_JUMP_SECONDS) -> float:
        """Возвращает величину скачка в секундах или 0, если часы шли ровно."""
        wall = time.time()
        mono = time.monotonic()
        wall_delta = wall - self._wall
        mono_delta = mono - self._mono
        self._wall = wall
        self._mono = mono
        jump = wall_delta - mono_delta
        if jump >= max(1.0, float(jump_seconds)):
            return jump
        if wall_delta < -2.0:
            # Часы перевели назад, в том числе из-за перехода на зимнее время.
            return wall_delta
        return 0.0
