"""Слой темы. Вид приложения меняется здесь, поведение экранов от темы не зависит."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, QSize, Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QCalendarWidget, QToolButton

from nvr.ui.icons import icons_dir
from nvr.ui.styles import APP_QSS

THEMES = {
    "neon": APP_QSS,
}

DEFAULT_THEME = "neon"

_ARROW_FILES = {
    "__ARROW_UP__": "arrow-up.png",
    "__ARROW_DOWN__": "arrow-down.png",
    "__ARROW_LEFT__": "arrow-left.png",
    "__ARROW_RIGHT__": "arrow-right.png",
}


def stylesheet(name: str = DEFAULT_THEME) -> str:
    qss = THEMES.get(name, THEMES[DEFAULT_THEME])
    folder = icons_dir()
    for token, filename in _ARROW_FILES.items():
        qss = qss.replace(token, (folder / filename).resolve().as_posix())
    return qss


def install_calendar_arrows(app) -> None:
    """Стрелки месяца в выпадающем календаре: штатные значки на тёмном фоне не видны."""
    filt = _CalendarArrowFilter(app)
    app.installEventFilter(filt)
    app._calendar_arrow_filter = filt


class _CalendarArrowFilter(QObject):
    def eventFilter(self, watched, event) -> bool:  # noqa: N802
        if event.type() in (QEvent.Type.Show, QEvent.Type.Polish) and isinstance(watched, QCalendarWidget):
            _set_calendar_nav_icons(watched)
        return False


def _set_calendar_nav_icons(calendar: QCalendarWidget) -> None:
    folder = icons_dir()
    prev = calendar.findChild(QToolButton, "qt_calendar_prevmonth")
    nxt = calendar.findChild(QToolButton, "qt_calendar_nextmonth")
    if prev is not None:
        prev.setIcon(QIcon(str(folder / "arrow-left.png")))
        prev.setIconSize(QSize(14, 14))
        prev.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
    if nxt is not None:
        nxt.setIcon(QIcon(str(folder / "arrow-right.png")))
        nxt.setIconSize(QSize(14, 14))
        nxt.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
