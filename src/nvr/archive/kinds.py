"""Тип записи архива: постоянная, по движению или ручная."""

from __future__ import annotations

from pathlib import Path

KIND_CONTINUOUS = "continuous"
KIND_MOTION = "motion"
KIND_MANUAL = "manual"
KIND_ALL = "all"
KINDS = (KIND_CONTINUOUS, KIND_MOTION, KIND_MANUAL)

KIND_LABELS = {
    KIND_ALL: "Все",
    KIND_CONTINUOUS: "Постоянная",
    KIND_MOTION: "По движению",
    KIND_MANUAL: "Ручная",
}


def kind_sidecar(path: Path) -> Path:
    return Path(str(path) + ".kind")


def read_kind(path: Path) -> str:
    sidecar = kind_sidecar(path)
    try:
        value = sidecar.read_text(encoding="utf-8").strip()
    except OSError:
        return KIND_CONTINUOUS
    return value if value in KINDS else KIND_CONTINUOUS


def write_kind(path: Path, kind: str) -> None:
    if kind not in KINDS:
        kind = KIND_CONTINUOUS
    sidecar = kind_sidecar(path)
    if sidecar.exists():
        return
    try:
        sidecar.write_text(kind, encoding="utf-8")
    except OSError:
        pass


def kind_for_mode(mode: str, *, manual: bool = False) -> str:
    if manual:
        return KIND_MANUAL
    if mode == "motion":
        return KIND_MOTION
    return KIND_CONTINUOUS
