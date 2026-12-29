"""Пересечение линии или вход в зону: пришёл / ушёл, заехал / выехал."""

from __future__ import annotations

from dataclasses import dataclass

from nvr.detect.tracker import Track
from nvr.models import CropRect, VisitLine


def line_side(line: VisitLine, x: float, y: float) -> float:
    return (line.x2 - line.x1) * (y - line.y1) - (line.y2 - line.y1) * (x - line.x1)


def point_in_zone(zone: CropRect, x: float, y: float) -> bool:
    rect = zone.clamp()
    return rect.x <= x <= rect.x + rect.w and rect.y <= y <= rect.y + rect.h


def direction_label(kind: str, inbound: bool) -> str:
    if kind == "vehicle":
        return "заехал" if inbound else "выехал"
    return "вошёл" if inbound else "вышел"


@dataclass
class Crossing:
    track_id: int
    kind: str
    direction: str
    inbound: bool
    confidence: float


class CrossingDetector:
    def __init__(self) -> None:
        self._side: dict[int, float] = {}
        self._inside: dict[int, bool] = {}
        self._fired: dict[int, float] = {}

    def update(
        self,
        tracks: list[Track],
        *,
        line: VisitLine | None,
        zone: CropRect | None,
        now: float,
        cooldown: float = 4.0,
    ) -> list[Crossing]:
        found: list[Crossing] = []
        live = {track.track_id for track in tracks if track.missed == 0 and track.hits >= 2}
        for track in tracks:
            if track.track_id not in live:
                continue
            inbound: bool | None = None
            if line is not None and line.valid():
                side = line_side(line, track.cx, track.cy)
                prev = self._side.get(track.track_id)
                self._side[track.track_id] = side
                if prev is not None and prev != 0 and side != 0 and (prev > 0) != (side > 0):
                    inbound = side > 0 if line.inside_positive else side < 0
            elif zone is not None:
                inside = point_in_zone(zone, track.cx, track.cy)
                prev_inside = self._inside.get(track.track_id)
                self._inside[track.track_id] = inside
                if prev_inside is not None and prev_inside != inside:
                    inbound = inside
            if inbound is None:
                continue
            last = self._fired.get(track.track_id, 0.0)
            if now - last < cooldown:
                continue
            self._fired[track.track_id] = now
            best = track.best or track.detection
            found.append(
                Crossing(
                    track_id=track.track_id,
                    kind=track.kind,
                    direction=direction_label(track.kind, inbound),
                    inbound=inbound,
                    confidence=best.confidence,
                )
            )
        stale = [key for key in self._side if key not in {track.track_id for track in self.tracks_alive(tracks)}]
        for key in stale:
            self._side.pop(key, None)
            self._inside.pop(key, None)
        return found

    def tracks_alive(self, tracks: list[Track]) -> list[Track]:
        return [track for track in tracks if track.missed <= 8]
