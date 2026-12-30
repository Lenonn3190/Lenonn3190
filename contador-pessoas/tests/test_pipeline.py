import time

import numpy as np

from app.vision import pipeline
from app.vision.detectors import Detection


class LiveCamera:
    """Câmera falsa a ~50 quadros por segundo."""

    live = True

    def read(self):
        time.sleep(0.02)
        return np.zeros((48, 64, 3), np.uint8)

    def release(self):
        pass


def run_worker(monkeypatch, store, service, detect, seconds=1.2):
    class Detector:
        pass

    Detector.detect = staticmethod(detect)
    monkeypatch.setattr(pipeline, "open_source", lambda *a, **k: LiveCamera())
    monkeypatch.setattr(pipeline, "build_detector", lambda *a, **k: Detector())
    worker = pipeline.CameraWorker(store.config.cameras[0], store, service)
    worker.start()
    time.sleep(seconds)
    frames = worker._frame_seq
    info = worker.info()
    worker.stop()
    worker.join(timeout=3)
    assert not worker.is_alive()
    return frames, info


def test_slow_detector_does_not_hold_the_video(monkeypatch, store, service):
    calls = []

    def detect(frame):
        calls.append(1)
        time.sleep(0.3)
        return [Detection((10, 10, 10, 20), 0.9)]

    frames, info = run_worker(monkeypatch, store, service, detect)
    assert len(calls) <= 5
    assert frames >= 3 * len(calls)
    assert info["frame_size"] == (64, 48)  # não amplia a imagem até frame_width


def test_detector_failure_keeps_the_video_and_reports_the_error(monkeypatch, store, service):
    def detect(frame):
        raise RuntimeError("falhou")

    frames, info = run_worker(monkeypatch, store, service, detect)
    assert frames > 10
    assert info["status"] == "error" and "falhou" in info["error"]
