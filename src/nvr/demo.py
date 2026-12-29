"""Демонстрационные камеры на локальных роликах — для проверки без реального ONVIF."""

from __future__ import annotations

import logging
import subprocess
from pathlib import Path

from nvr.models import SPLIT_TOP_BOTTOM, Camera
from nvr.recorder.ffmpeg import find_ffmpeg
from nvr.winproc import hidden_kwargs

log = logging.getLogger(__name__)


def resources_dir() -> Path:
    import sys

    here = Path(__file__).resolve()
    candidates = []
    if getattr(sys, "frozen", False):
        meipass = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
        candidates.extend(
            [
                meipass / "resources" / "demo",
                Path(sys.executable).parent / "resources" / "demo",
                Path(sys.executable).parent / "_internal" / "resources" / "demo",
            ]
        )
    candidates.extend(
        [
            here.parents[2] / "resources" / "demo",
            here.parents[1] / "resources" / "demo",
            Path.cwd() / "resources" / "demo",
        ]
    )
    for path in candidates:
        if path.exists():
            return path
    return candidates[0]


def _still_to_video(still: Path, dest: Path, size: str) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists() and dest.stat().st_size > 1000:
        return
    ffmpeg = find_ffmpeg()
    cmd = [
        ffmpeg,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-loop",
        "1",
        "-i",
        str(still),
        "-t",
        "8",
        "-r",
        "10",
        "-vf",
        f"scale={size}:force_original_aspect_ratio=decrease,pad={size}:(ow-iw)/2:(oh-ih)/2",
        "-pix_fmt",
        "yuv420p",
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        str(dest),
    ]
    subprocess.run(
        cmd,
        check=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        **hidden_kwargs(),
    )


def ensure_demo_media(cache_dir: Path) -> dict[str, Path]:
    src = resources_dir()
    cache_dir.mkdir(parents=True, exist_ok=True)
    mapping = {
        "dvor": (src / "dvor_dual.jpg", cache_dir / "dvor_dual.mp4", "1280:720"),
        "kalitka": (src / "kalitka.jpg", cache_dir / "kalitka.mp4", "960:540"),
        "garazh": (src / "garazh.jpg", cache_dir / "garazh.mp4", "960:540"),
    }
    result: dict[str, Path] = {}
    for key, (still, video, size) in mapping.items():
        if not still.exists():
            raise FileNotFoundError(f"Нет демо-кадра {still}")
        _still_to_video(still, video, size)
        result[key] = video
    return result


def demo_cameras(cache_dir: Path) -> list[Camera]:
    media = ensure_demo_media(cache_dir)
    dvor = Camera(
        id="demo-dvor",
        name="Двор (2 объектива)",
        host="demo",
        main_rtsp=str(media["dvor"]),
        sub_rtsp=str(media["dvor"]),
        split_mode=SPLIT_TOP_BOTTOM,
        channel_names=["Двор — верх", "Двор — низ"],
        ptz_supported=True,
        recording_mode="continuous",
        record_layout="channels",
        manufacturer="Demo",
        model="DualLens",
    )
    kalitka = Camera(
        id="demo-kalitka",
        name="Калитка",
        host="demo",
        main_rtsp=str(media["kalitka"]),
        sub_rtsp=str(media["kalitka"]),
        ptz_supported=True,
        recording_mode="off",
        manufacturer="Demo",
        model="Bullet",
    )
    garazh = Camera(
        id="demo-garazh",
        name="Гараж",
        host="demo",
        main_rtsp=str(media["garazh"]),
        sub_rtsp=str(media["garazh"]),
        ptz_supported=False,
        recording_mode="off",
        manufacturer="Demo",
        model="Bullet",
    )
    return [dvor, kalitka, garazh]
