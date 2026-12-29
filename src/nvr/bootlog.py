"""Ранний журнал и перехват необработанных ошибок."""

from __future__ import annotations

import faulthandler
import logging
import sys
import threading
import traceback
from pathlib import Path

from nvr.paths import log_file

log = logging.getLogger("nvr.boot")

_FAULT_HANDLE = None
_HOOKS_INSTALLED = False


def boot_log(message: str) -> None:
    """Пишет строку в журнал даже до настройки logging."""
    path = log_file()
    try:
        with path.open("a", encoding="utf-8") as handle:
            handle.write(message.rstrip() + "\n")
            handle.flush()
    except OSError:
        pass


def setup_logging() -> Path:
    path = log_file()
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    formatter = logging.Formatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    already = any(
        isinstance(handler, logging.FileHandler) and Path(getattr(handler, "baseFilename", "")) == path
        for handler in root.handlers
    )
    if not already:
        file_handler = logging.FileHandler(path, encoding="utf-8")
        file_handler.setFormatter(formatter)
        root.addHandler(file_handler)
    if sys.stdout is not None and not any(isinstance(handler, logging.StreamHandler) and not isinstance(handler, logging.FileHandler) for handler in root.handlers):
        stream_handler = logging.StreamHandler(sys.stdout)
        stream_handler.setFormatter(formatter)
        root.addHandler(stream_handler)
    _enable_faulthandler(path)
    install_exception_hooks()
    log.info("Журнал: %s", path)
    return path


def _enable_faulthandler(path: Path) -> None:
    global _FAULT_HANDLE
    try:
        if _FAULT_HANDLE is None:
            _FAULT_HANDLE = path.open("a", encoding="utf-8")
        faulthandler.enable(file=_FAULT_HANDLE, all_threads=True)
    except Exception:
        log.exception("Не удалось включить faulthandler")


def install_exception_hooks() -> None:
    global _HOOKS_INSTALLED
    if _HOOKS_INSTALLED:
        return
    sys.excepthook = _excepthook
    threading.excepthook = _thread_excepthook
    _HOOKS_INSTALLED = True


def _format_exception(exc_type, exc, tb) -> str:
    return "".join(traceback.format_exception(exc_type, exc, tb))


def _excepthook(exc_type, exc, tb) -> None:
    text = _format_exception(exc_type, exc, tb)
    try:
        log.critical("Необработанная ошибка:\n%s", text)
    except Exception:
        boot_log(text)
    show_crash_dialog(text)


def _thread_excepthook(args: threading.ExceptHookArgs) -> None:
    text = _format_exception(args.exc_type, args.exc_value, args.exc_traceback)
    try:
        log.critical("Необработанная ошибка в потоке %s:\n%s", args.thread, text)
    except Exception:
        boot_log(text)


def show_crash_dialog(details: str) -> None:
    path = log_file()
    message = (
        "Программа остановилась из-за ошибки.\n\n"
        f"Журнал: {path}\n\n"
        "Передайте этот файл, если нужна помощь."
    )
    try:
        from PySide6.QtWidgets import QApplication, QMessageBox

        app = QApplication.instance()
        if app is not None:
            box = QMessageBox()
            box.setIcon(QMessageBox.Icon.Critical)
            box.setWindowTitle("Ошибка")
            box.setText(message)
            box.setDetailedText(details[-4000:])
            box.exec()
            return
    except Exception:
        pass
    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.user32.MessageBoxW(None, message, "Видеонаблюдение ONVIF", 0x10)
            return
        except Exception:
            pass
    try:
        sys.stderr.write(message + "\n")
    except Exception:
        pass
