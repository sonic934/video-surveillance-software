"""Простой трекер рамок: IoU, без нейросети. Хватает для линии прохода."""

from __future__ import annotations

from dataclasses import dataclass, field

from nvr.detect.objects import Detection


def iou(a: Detection, b: Detection) -> float:
    ax2, ay2 = a.x + a.w, a.y + a.h
    bx2, by2 = b.x + b.w, b.y + b.h
    ix1, iy1 = max(a.x, b.x), max(a.y, b.y)
    ix2, iy2 = min(ax2, bx2), min(ay2, by2)
    iw, ih = max(0.0, ix2 - ix1), max(0.0, iy2 - iy1)
    inter = iw * ih
    union = a.w * a.h + b.w * b.h - inter
    if union <= 0:
        return 0.0
    return inter / union


@dataclass
class Track:
    track_id: int
    kind: str
    detection: Detection
    missed: int = 0
    hits: int = 1
    history: list[tuple[float, float]] = field(default_factory=list)
    best: Detection | None = None

    @property
    def cx(self) -> float:
        return self.detection.cx

    @property
    def cy(self) -> float:
        return self.detection.cy


class IouTracker:
    def __init__(self, iou_threshold: float = 0.3, max_missed: int = 8) -> None:
        self.iou_threshold = iou_threshold
        self.max_missed = max_missed
        self._next_id = 1
        self.tracks: list[Track] = []

    def update(self, detections: list[Detection], high_confidence: float = 0.0) -> list[Track]:
        """Сначала связывает уверенные рамки, слабые только продолжают уже начатый трек."""
        unmatched = set(range(len(detections)))
        assigned: set[int] = set()
        high = {index for index, det in enumerate(detections) if det.confidence >= high_confidence}
        self._associate(detections, unmatched, assigned, high)
        low = unmatched - high
        self._associate(detections, unmatched, assigned, low)
        for ti, track in enumerate(self.tracks):
            if ti not in assigned:
                track.missed += 1
        self.tracks = [track for track in self.tracks if track.missed <= self.max_missed]
        for di in list(unmatched):
            if di not in high and high_confidence > 0:
                continue
            det = detections[di]
            self.tracks.append(
                Track(
                    track_id=self._next_id,
                    kind=det.kind,
                    detection=det,
                    history=[(det.cx, det.cy)],
                    best=det,
                )
            )
            self._next_id += 1
        return list(self.tracks)

    def _associate(
        self,
        detections: list[Detection],
        unmatched: set[int],
        assigned: set[int],
        allowed: set[int],
    ) -> None:
        pairs: list[tuple[float, int, int]] = []
        for ti, track in enumerate(self.tracks):
            if ti in assigned:
                continue
            for di in allowed:
                if di not in unmatched:
                    continue
                det = detections[di]
                if det.kind != track.kind:
                    continue
                score = iou(track.detection, det)
                if score >= self.iou_threshold:
                    pairs.append((score, ti, di))
        pairs.sort(reverse=True)
        for _score, ti, di in pairs:
            if ti in assigned or di not in unmatched:
                continue
            track = self.tracks[ti]
            det = detections[di]
            track.detection = det
            track.missed = 0
            track.hits += 1
            track.history.append((det.cx, det.cy))
            track.history = track.history[-24:]
            if track.best is None or det.confidence >= track.best.confidence:
                track.best = det
            assigned.add(ti)
            unmatched.remove(di)
