"""Слой темы. Вид приложения меняется здесь, поведение экранов от темы не зависит."""

from __future__ import annotations

from nvr.ui.styles import APP_QSS

THEMES = {
    "neon": APP_QSS,
}

DEFAULT_THEME = "neon"


def stylesheet(name: str = DEFAULT_THEME) -> str:
    return THEMES.get(name, THEMES[DEFAULT_THEME])
