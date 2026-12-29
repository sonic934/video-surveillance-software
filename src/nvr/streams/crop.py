"""Обрезка кадра для виртуальных каналов двухлинзовых камер."""

from __future__ import annotations

import numpy as np

from nvr.models import CropRect


def crop_frame(frame: np.ndarray, crop: CropRect | None) -> np.ndarray:
    if frame is None or frame.size == 0:
        return frame
    if crop is None:
        return frame
    height, width = frame.shape[:2]
    x, y, w, h = crop.to_pixels(width, height)
    return frame[y : y + h, x : x + w].copy()


def crop_jpeg_region(frame: np.ndarray, crop: CropRect | None) -> np.ndarray:
    return crop_frame(frame, crop)
