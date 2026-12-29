"""Значок в области уведомлений Windows."""

from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtGui import QAction, QIcon
from PySide6.QtWidgets import QMenu, QSystemTrayIcon, QWidget

from nvr.ui import strings as S


def app_icon() -> QIcon:
    for path in _icon_candidates():
        if path.is_file():
            icon = QIcon(str(path))
            if not icon.isNull():
                return icon
    return QIcon()


def _icon_candidates() -> list[Path]:
    here = Path(__file__).resolve()
    roots = [
        Path(sys.executable).resolve().parent,
        here.parents[3] / "resources",
        here.parents[2] / "resources",
        Path.cwd() / "resources",
    ]
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        roots.insert(0, Path(sys._MEIPASS))
    return [root / "onvifnvr.ico" for root in roots]


class TrayController:
    def __init__(self, window: QWidget) -> None:
        self.window = window
        self.icon = QSystemTrayIcon(app_icon(), window)
        self.icon.setToolTip(S.APP_TITLE)
        self.menu = QMenu(window)
        self.action_open = QAction(S.TRAY_OPEN, self.menu)
        self.action_record = QAction(S.TRAY_RECORD_OFF, self.menu)
        self.action_lock = QAction(S.TRAY_LOCK, self.menu)
        self.action_quit = QAction(S.TRAY_QUIT, self.menu)
        self.menu.addAction(self.action_open)
        self.menu.addAction(self.action_record)
        self.menu.addAction(self.action_lock)
        self.menu.addSeparator()
        self.menu.addAction(self.action_quit)
        self.icon.setContextMenu(self.menu)
        self.icon.activated.connect(self._on_activated)

    @staticmethod
    def available() -> bool:
        return QSystemTrayIcon.isSystemTrayAvailable()

    def show(self) -> None:
        self.icon.show()

    def hide(self) -> None:
        self.icon.hide()

    def is_visible(self) -> bool:
        return self.icon.isVisible()

    def set_recording(self, active: bool) -> None:
        self.action_record.setText(S.TRAY_RECORD_ON if active else S.TRAY_RECORD_OFF)
        tip = S.APP_TITLE + (" — запись" if active else "")
        self.icon.setToolTip(tip)

    def _on_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            opener = getattr(self.window, "restore_from_tray", None)
            if callable(opener):
                opener()
