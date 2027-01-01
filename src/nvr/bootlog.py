"""Ранний журнал и перехват необработанных ошибок."""

from __future__ import annotations

import faulthandler
import logging
import re
import sys
import threading
import traceback
from pathlib import Path

from nvr.paths import log_file

log = logging.getLogger("nvr.boot")

_FAULT_HANDLE = None
_HOOKS_INSTALLED = False
_DIALOG_SHOWN = False
_DIALOG_LOCK = threading.Lock()
_BOT_URL = re.compile(r"/bot[^/\s\"']+/", re.IGNORECASE)
_URL_USERINFO = re.compile(r"(://[^:/?#\s]+):([^@/?#\s]+)@", re.IGNORECASE)
_QUERY_SECRET = re.compile(
    r"([?&](?:password|passwd|pwd|access_token|token)=)([^&\s\"']+)",
    re.IGNORECASE,
)


def redact_secrets(text: str) -> str:
    """Убирает токен Telegram, пароль из RTSP/HTTP URL и секреты из query-строки."""
    value = text or ""
    value = _BOT_URL.sub("/bot<redacted>/", value)
    value = _URL_USERINFO.sub(r"\1:<redacted>@", value)
    value = _QUERY_SECRET.sub(r"\1<redacted>", value)
    return value


class RedactingFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return redact_secrets(super().format(record))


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
    formatter = RedactingFormatter("%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    already = any(
        isinstance(handler, logging.FileHandler) and Path(getattr(handler, "baseFilename", "")) == path
        for handler in root.handlers
    )
    if not already:
        file_handler = logging.FileHandler(path, encoding="utf-8")
        file_handler.setFormatter(formatter)
        root.addHandler(file_handler)
    else:
        for handler in root.handlers:
            if isinstance(handler, logging.FileHandler) and Path(getattr(handler, "baseFilename", "")) == path:
                handler.setFormatter(formatter)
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


def fault_handle():
    return _FAULT_HANDLE


def _format_exception(exc_type, exc, tb) -> str:
    """Полный стек. Если Qt передал ошибку без traceback, пишем текущий стек потока."""
    parts = traceback.format_exception(exc_type, exc, tb)
    text = "".join(parts).strip()
    if tb is None or "Traceback" not in text:
        stack = "".join(traceback.format_stack())
        thread = threading.current_thread()
        text = (
            f"{text or getattr(exc_type, '__name__', 'Error')}\n"
            f"Поток: {thread.name}\n"
            f"{stack}"
        )
    return redact_secrets(text)


def _on_gui_thread() -> bool:
    if threading.current_thread() is not threading.main_thread():
        return False
    try:
        from PySide6.QtCore import QThread
        from PySide6.QtWidgets import QApplication

        app = QApplication.instance()
        if app is None:
            return True
        return QThread.currentThread() is app.thread()
    except Exception:
        return True


def _excepthook(exc_type, exc, tb) -> None:
    text = _format_exception(exc_type, exc, tb)
    try:
        log.critical("Необработанная ошибка:\n%s", text)
    except Exception:
        boot_log(text)
    # PySide вызывает sys.excepthook и для ошибок фоновых потоков.
    # Модальное окно оттуда рисуется пустым и держит интерфейс.
    if not _on_gui_thread():
        return
    show_crash_dialog(text)


def _thread_excepthook(args: threading.ExceptHookArgs) -> None:
    text = _format_exception(args.exc_type, args.exc_value, args.exc_traceback)
    try:
        log.critical("Необработанная ошибка в потоке %s:\n%s", args.thread, text)
    except Exception:
        boot_log(text)


def show_crash_dialog(details: str) -> None:
    """Показывает одно окно фатальной ошибки и только из GUI-потока."""
    global _DIALOG_SHOWN
    if not _on_gui_thread():
        log.error("Диалог ошибки не показан: вызов не из GUI-потока")
        return
    with _DIALOG_LOCK:
        if _DIALOG_SHOWN:
            return
        _DIALOG_SHOWN = True
    path = log_file()
    message = (
        "Программа остановилась из-за ошибки.\n\n"
        f"Журнал: {path}\n\n"
        "Передайте этот файл, если нужна помощь."
    )
    try:
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QApplication, QMessageBox

        app = QApplication.instance()
        if app is not None:
            def _show() -> None:
                box = QMessageBox()
                box.setIcon(QMessageBox.Icon.Critical)
                box.setWindowTitle("Ошибка")
                box.setText(message)
                box.setDetailedText((details or "")[-4000:])
                box.exec()

            if QThread_is_gui(app):
                _show()
            else:
                QTimer.singleShot(0, _show)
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


def QThread_is_gui(app) -> bool:
    from PySide6.QtCore import QThread

    return QThread.currentThread() is app.thread()
