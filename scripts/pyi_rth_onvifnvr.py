"""Первая запись в журнал после распаковки onefile, до основного скрипта."""

from __future__ import annotations

import os
import sys
from datetime import datetime
from pathlib import Path


def _log_path() -> Path:
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        folder = Path(base) / "OnvifNvr" / "logs"
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
        folder = Path(base) / "onvif-nvr" / "logs"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / "app.log"


def _write(message: str) -> None:
    try:
        stamp = datetime.now().isoformat(timespec="seconds")
        with _log_path().open("a", encoding="utf-8") as handle:
            handle.write(f"{stamp} [BOOT] {message}\n")
            handle.flush()
    except OSError:
        pass


_write(
    "runtime hook "
    f"pid={os.getpid()} frozen={getattr(sys, 'frozen', False)} "
    f"exe={sys.executable} meipass={getattr(sys, '_MEIPASS', '')}"
)
