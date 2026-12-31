"""Сторож GUI-потока: если окно не отвечает дольше 2 с, пишет стеки в журнал."""

from __future__ import annotations

import faulthandler
import logging
import threading
import time

log = logging.getLogger(__name__)

_WATCHDOG: "GuiWatchdog | None" = None


class GuiWatchdog:
    def __init__(self, stall_seconds: float = 2.0, pulse_ms: int = 400) -> None:
        self.stall_seconds = stall_seconds
        self.pulse_ms = pulse_ms
        self._beat = time.monotonic()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._timer = None
        self._dumped = False
        self._fault_file = None

    def start(self, fault_file=None) -> None:
        from PySide6.QtCore import QTimer

        self._fault_file = fault_file
        self._beat = time.monotonic()
        if self._timer is None:
            self._timer = QTimer()
            self._timer.timeout.connect(self.pulse)
            self._timer.start(self.pulse_ms)
        if self._thread is None or not self._thread.is_alive():
            self._stop.clear()
            self._thread = threading.Thread(target=self._watch, name="gui-watchdog", daemon=True)
            self._thread.start()

    def pulse(self) -> None:
        self._beat = time.monotonic()
        self._dumped = False

    def stop(self) -> None:
        self._stop.set()
        if self._timer is not None:
            self._timer.stop()

    def stalled_for(self, now: float | None = None) -> float:
        return (now if now is not None else time.monotonic()) - self._beat

    def dump_if_stalled(self, now: float | None = None) -> bool:
        lag = self.stalled_for(now)
        if lag <= self.stall_seconds or self._dumped:
            return False
        self._dumped = True
        log.error("GUI поток не отвечает %.1f с. Ниже стеки всех потоков.", lag)
        handle = self._fault_file
        try:
            if handle is not None:
                handle.write(f"\n--- GUI stall {lag:.1f}s ---\n")
                handle.flush()
                faulthandler.dump_traceback(file=handle, all_threads=True)
                handle.flush()
            else:
                faulthandler.dump_traceback(all_threads=True)
        except Exception:
            log.exception("Не удалось записать стек зависшего GUI")
        return True

    def _watch(self) -> None:
        while not self._stop.wait(0.4):
            self.dump_if_stalled()


def start_gui_watchdog(fault_file=None) -> GuiWatchdog:
    global _WATCHDOG
    if _WATCHDOG is None:
        _WATCHDOG = GuiWatchdog()
    _WATCHDOG.start(fault_file)
    return _WATCHDOG
