"""Детектор нельзя вызывать из нескольких потоков без блокировки."""

from __future__ import annotations

import threading
import time

import numpy as np

from nvr.detect.objects import INPUT_SIZE, ObjectDetector, _letterbox, find_model
from nvr.models import SPLIT_TOP_BOTTOM, Camera, CropRect
from nvr.recorder.ffmpeg_log import FfmpegStderrGate, is_decoder_join_noise
from nvr.streams.presenter import LivePresenter


class _CountingNet:
    def __init__(self) -> None:
        self.inside = 0
        self.max_inside = 0
        self.calls = 0
        self._guard = threading.Lock()

    def setInput(self, blob) -> None:
        assert blob.shape == (1, 3, INPUT_SIZE, INPUT_SIZE)
        with self._guard:
            self.inside += 1
            self.max_inside = max(self.max_inside, self.inside)
            self.calls += 1

    def forward(self):
        time.sleep(0.01)
        with self._guard:
            self.inside -= 1
        return np.zeros((1, 84, 8400), dtype=np.float32)


def _detector_with_net(net) -> ObjectDetector:
    detector = ObjectDetector.__new__(ObjectDetector)
    detector.model_path = None
    detector._net = net
    detector._infer_lock = threading.Lock()
    detector.load_error = ""
    detector.last_infer_at = 0.0
    detector.last_infer_ms = 0.0
    detector.last_detections = 0
    detector.infer_count = 0
    detector.person_count = 0
    return detector


def test_letterbox_keeps_fixed_blob_shape():
    for shape in ((360, 640, 3), (720, 1280, 3), (1440, 2560, 3), (200, 80, 3)):
        blob, _scale, _pad_x, _pad_y = _letterbox(np.zeros(shape, dtype=np.uint8))
        assert blob.shape == (1, 3, INPUT_SIZE, INPUT_SIZE)


def test_concurrent_detect_does_not_overlap_on_the_same_net():
    net = _CountingNet()
    detector = _detector_with_net(net)
    errors: list[str] = []

    def worker(seed: int, shape: tuple[int, int, int], crop: CropRect | None) -> None:
        frame = np.random.default_rng(seed).integers(0, 255, shape, dtype=np.uint8)
        try:
            for _ in range(6):
                detector.detect(frame, crop, confidence=0.28, classes={"person", "vehicle"})
        except Exception as exc:
            errors.append(str(exc))

    camera = Camera(split_mode=SPLIT_TOP_BOTTOM)
    top, bottom = camera.channels()
    threads = [
        threading.Thread(target=worker, args=(1, (720, 1280, 3), None)),
        threading.Thread(target=worker, args=(2, (720, 1280, 3), top.crop)),
        threading.Thread(target=worker, args=(3, (360, 640, 3), bottom.crop)),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == []
    assert net.calls == 18
    assert net.max_inside == 1


def test_detect_failure_returns_empty_list():
    class _BrokenNet:
        def setInput(self, blob) -> None:
            return None

        def forward(self):
            raise RuntimeError("forwardGraph")

    detector = _detector_with_net(_BrokenNet())
    frame = np.zeros((64, 64, 3), dtype=np.uint8)
    assert detector.detect(frame) == []


def test_real_model_survives_concurrent_detect():
    if find_model() is None:
        return
    detector = ObjectDetector()
    assert detector.available, detector.status_text()
    errors: list[str] = []
    camera = Camera(split_mode=SPLIT_TOP_BOTTOM)
    crops = [None, camera.channels()[0].crop, camera.channels()[1].crop]

    def worker(seed: int, crop) -> None:
        frame = np.random.default_rng(seed).integers(0, 40, (480, 640, 3), dtype=np.uint8)
        try:
            for _ in range(4):
                detector.detect(frame, crop, confidence=0.28, classes={"person", "vehicle"})
        except Exception as exc:
            errors.append(f"{type(exc).__name__}: {exc}")

    threads = [threading.Thread(target=worker, args=(index, crops[index])) for index in range(3)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == []
    # Сеть остаётся рабочей после параллельных вызовов.
    detector.detect(np.zeros((240, 320, 3), dtype=np.uint8))
    assert detector.infer_count >= 13


def test_hevc_rps_warnings_are_collapsed():
    assert is_decoder_join_noise("[hevc @ 000001e8748483c0] Error constructing the frame RPS.")
    assert is_decoder_join_noise("[hevc @ 000001e8748483c0] Could not find ref with POC 36")
    assert not is_decoder_join_noise("Error submitting a packet to the muxer: Invalid argument")
    gate = FfmpegStderrGate(summary_every=30.0, lasting_after=8.0)
    first = gate.feed("[hevc @ 1] Error constructing the frame RPS.", 10.0)
    assert len(first) == 1
    assert first[0][0] == "info"
    assert "ключевой кадр" in first[0][1]
    hidden = 0
    for index in range(40):
        hidden += len(gate.feed("[hevc @ 1] Could not find ref with POC 36", 10.1 + index * 0.01))
    assert hidden == 0
    lasting = gate.feed("[hevc @ 1] Error constructing the frame RPS.", 18.5)
    assert lasting and "не только старт" in lasting[0][1]
    flushed = gate.flush()
    assert flushed and "предупреждений HEVC" in flushed[0][1]
    other = gate.feed("Error muxing a packet", 20.0)
    assert other == [("warning", "Error muxing a packet")]


def test_presenter_keeps_running_after_detection_error():
    import pytest

    pytest.importorskip("PySide6")

    class _Stream:
        def latest_frame(self, quality=None):
            return np.zeros((32, 32, 3), dtype=np.uint8)

    class _Streams:
        def __init__(self) -> None:
            self._streams = {"cam": _Stream()}

        def get(self, camera_id):
            return self._streams.get(camera_id)

    class _Recorder:
        def __init__(self) -> None:
            self.calls = 0

        def on_frame(self, camera_id, frame):
            self.calls += 1
            raise RuntimeError("cv2.error")

    recorder = _Recorder()
    presenter = LivePresenter(_Streams(), recorder)
    presenter.start()
    deadline = time.time() + 2.0
    while recorder.calls < 2 and time.time() < deadline:
        time.sleep(0.05)
    alive = presenter._thread is not None and presenter._thread.is_alive()
    presenter.stop()
    assert recorder.calls >= 2
    assert alive
