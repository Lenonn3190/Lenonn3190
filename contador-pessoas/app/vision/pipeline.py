"""Pipeline por câmera: captura → detecção → rastreio → cercas → contagem.

Cada câmera roda em sua própria thread. O último quadro anotado fica
disponível em JPEG para o stream MJPEG do painel.
"""

from __future__ import annotations

import logging
import math
import threading
import time
from dataclasses import dataclass

import cv2
import numpy as np

from app.config import CameraConfig, ConfigStore, FenceConfig
from app.domain.counter import OccupancyService
from app.vision.detectors import DetectorError, build_detector
from app.vision.geometry import Direction, LineCrossingCounter
from app.vision.sources import FrameSource, open_source
from app.vision.tracker import CentroidTracker

log = logging.getLogger(__name__)

COLOR_FENCE = (255, 200, 60)
COLOR_IN = (120, 220, 90)
COLOR_OUT = (80, 110, 255)
COLOR_TRACK = (255, 255, 255)


@dataclass
class _FenceRuntime:
    config: FenceConfig
    counter: LineCrossingCounter
    a: tuple[int, int]
    b: tuple[int, int]
    flash_until: float = 0.0
    flash_color: tuple[int, int, int] = COLOR_FENCE


class CameraWorker(threading.Thread):
    def __init__(self, camera: CameraConfig, config_store: ConfigStore, service: OccupancyService) -> None:
        super().__init__(name=f"camera-{camera.id}", daemon=True)
        self.camera = camera
        self._store = config_store
        self._service = service
        self._stop_event = threading.Event()
        self._frame_cond = threading.Condition()
        self._jpegs: dict[str, bytes] = {}
        self._frame_seq = 0
        self._plain_viewers = 0  # editor de cercas: imagem sem as cercas desenhadas
        self._fences: list[_FenceRuntime] = []
        self._fence_version = -1
        self._frame_size: tuple[int, int] | None = None
        self.status = "starting"
        self.error: str | None = None
        self.fps = 0.0

    # ------------------------------------------------------------- interface
    def stop(self) -> None:
        self._stop_event.set()

    def info(self) -> dict:
        return {
            "id": self.camera.id,
            "name": self.camera.name,
            "status": self.status,
            "error": self.error,
            "fps": round(self.fps, 1),
            "detector": self.camera.detector,
            "frame_size": self._frame_size,
        }

    def latest_jpeg(self, variant: str = "full") -> bytes | None:
        return self._jpegs.get(variant) or self._jpegs.get("full")

    def wait_frame(self, last_seq: int, timeout: float = 2.0, variant: str = "full") -> tuple[int, bytes | None]:
        with self._frame_cond:
            self._frame_cond.wait_for(lambda: self._frame_seq != last_seq or self._stop_event.is_set(), timeout)
            return self._frame_seq, self.latest_jpeg(variant)

    def add_plain_viewer(self, delta: int) -> None:
        """Conta quem assiste a variante sem cercas; só a codificamos se houver alguém."""
        with self._frame_cond:
            self._plain_viewers = max(0, self._plain_viewers + delta)

    # ------------------------------------------------------------------ loop
    def run(self) -> None:
        config = self._store.config
        try:
            detector = build_detector(self.camera.detector, config)
        except (DetectorError, cv2.error) as exc:
            self._fail(str(exc))
            return
        source: FrameSource = open_source(self.camera.source, self.camera.loop_file, self.camera.max_fps)
        tracker: CentroidTracker | None = None
        min_interval = 1.0 / self.camera.max_fps
        quality = [int(cv2.IMWRITE_JPEG_QUALITY), config.server.jpeg_quality]
        self.status = "running"
        last_tick = time.perf_counter()

        try:
            while not self._stop_event.is_set():
                started = time.perf_counter()
                frame = source.read()
                if frame is None:
                    self.status = "reconnecting"
                    continue
                self.status, self.error = "running", None
                frame = self._resize(frame)
                h, w = frame.shape[:2]
                diagonal = math.hypot(w, h)
                if tracker is None or self._frame_size != (w, h):
                    self._frame_size = (w, h)
                    t = config.tracker
                    tracker = CentroidTracker(t.max_distance_ratio * diagonal, t.max_disappeared, t.min_hits)
                    self._fence_version = -1
                self._sync_fences(w, h, diagonal)

                detections = detector.detect(frame)
                tracker.update(detections)
                confirmed = tracker.confirmed()
                self._count(confirmed, {t.id for t in tracker.tracks})

                jpegs: dict[str, bytes] = {}
                self._draw_tracks(frame, confirmed)
                if self._plain_viewers:
                    ok, buffer = cv2.imencode(".jpg", frame, quality)
                    if ok:
                        jpegs["plain"] = buffer.tobytes()
                self._draw_fences(frame)
                ok, buffer = cv2.imencode(".jpg", frame, quality)
                if ok:
                    jpegs["full"] = buffer.tobytes()
                with self._frame_cond:
                    self._jpegs = jpegs
                    self._frame_seq += 1
                    self._frame_cond.notify_all()

                now = time.perf_counter()
                self.fps = 0.9 * self.fps + 0.1 * (1.0 / max(now - last_tick, 1e-6))
                last_tick = now
                remaining = min_interval - (now - started)
                if remaining > 0:
                    self._stop_event.wait(remaining)
        except Exception as exc:  # noqa: BLE001 - registra e mantém o servidor de pé
            log.exception("Erro na câmera %s", self.camera.id)
            self._fail(str(exc))
        finally:
            source.release()
            with self._frame_cond:
                self._frame_cond.notify_all()

    # --------------------------------------------------------------- helpers
    def _fail(self, message: str) -> None:
        self.status, self.error = "error", message
        log.error("Câmera %s: %s", self.camera.id, message)

    def _resize(self, frame: np.ndarray) -> np.ndarray:
        h, w = frame.shape[:2]
        target = self.camera.frame_width
        if w == target:
            return frame
        return cv2.resize(frame, (target, round(h * target / w)), interpolation=cv2.INTER_AREA)

    def _sync_fences(self, w: int, h: int, diagonal: float) -> None:
        """Recria as cercas quando a configuração muda (versão diferente)."""
        if self._fence_version == self._store.version:
            return
        config = self._store.config
        hysteresis = config.counting.hysteresis_ratio * diagonal
        runtimes = []
        for fence in config.fences_for_camera(self.camera.id):
            a = (fence.p1[0] * w, fence.p1[1] * h)
            b = (fence.p2[0] * w, fence.p2[1] * h)
            inside = 1 if fence.inside_side == "right" else -1
            runtimes.append(
                _FenceRuntime(
                    fence,
                    LineCrossingCounter(a, b, inside, hysteresis),
                    (int(a[0]), int(a[1])),
                    (int(b[0]), int(b[1])),
                )
            )
        self._fences = runtimes
        self._fence_version = self._store.version

    def _count(self, confirmed, active_ids: set[int]) -> None:
        now = time.monotonic()
        for runtime in self._fences:
            runtime.counter.retain(active_ids)
            for track in confirmed:
                direction = runtime.counter.update(track.id, track.anchor(self.camera.anchor))
                if direction is None:
                    continue
                fence = runtime.config
                self._service.register_crossing(
                    fence.room_id,
                    direction.value,
                    outside_room_id=fence.outside_room_id,
                    fence_id=fence.id,
                    camera_id=self.camera.id,
                    track_id=track.id,
                )
                runtime.flash_until = now + 0.6
                runtime.flash_color = COLOR_IN if direction is Direction.IN else COLOR_OUT
                log.info("Cerca %s: track %s %s", fence.id, track.id, direction.value)

    def _draw_fences(self, frame: np.ndarray) -> None:
        now = time.monotonic()
        for runtime in self._fences:
            color = runtime.flash_color if now < runtime.flash_until else COLOR_FENCE
            cv2.line(frame, runtime.a, runtime.b, color, 3, cv2.LINE_AA)
            # Seta indicando o sentido de ENTRADA (para o lado interno).
            mx, my = (runtime.a[0] + runtime.b[0]) / 2, (runtime.a[1] + runtime.b[1]) / 2
            dx, dy = runtime.b[0] - runtime.a[0], runtime.b[1] - runtime.a[1]
            length = math.hypot(dx, dy) or 1.0
            # Normal à direita em coordenadas de imagem: (-dy, dx)
            nx, ny = -dy / length, dx / length
            if runtime.config.inside_side == "left":
                nx, ny = -nx, -ny
            tip = (int(mx + nx * 40), int(my + ny * 40))
            cv2.arrowedLine(frame, (int(mx), int(my)), tip, COLOR_IN, 2, cv2.LINE_AA, tipLength=0.35)
            cv2.putText(
                frame,
                runtime.config.name,
                (runtime.a[0] + 6, runtime.a[1] - 8),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.5,
                COLOR_FENCE,
                1,
                cv2.LINE_AA,
            )

    def _draw_tracks(self, frame: np.ndarray, confirmed) -> None:
        for track in confirmed:
            x, y, w, h = track.bbox
            cv2.rectangle(frame, (x, y), (x + w, y + h), COLOR_TRACK, 1, cv2.LINE_AA)
            ax, ay = track.anchor(self.camera.anchor)
            cv2.circle(frame, (int(ax), int(ay)), 4, COLOR_FENCE, -1, cv2.LINE_AA)
            cv2.putText(
                frame, f"#{track.id}", (x, max(12, y - 6)), cv2.FONT_HERSHEY_SIMPLEX, 0.45, COLOR_TRACK, 1, cv2.LINE_AA
            )


class CameraManager:
    def __init__(self, config_store: ConfigStore, service: OccupancyService) -> None:
        self._store = config_store
        self._service = service
        self.workers: dict[str, CameraWorker] = {}

    def start(self) -> None:
        for camera in self._store.config.cameras:
            if camera.enabled:
                worker = CameraWorker(camera, self._store, self._service)
                self.workers[camera.id] = worker
                worker.start()

    def stop(self) -> None:
        for worker in self.workers.values():
            worker.stop()
        for worker in self.workers.values():
            worker.join(timeout=3)

    def get(self, camera_id: str) -> CameraWorker | None:
        return self.workers.get(camera_id)
