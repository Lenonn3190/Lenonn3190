"""Pipeline por câmera: captura → detecção → rastreio → cercas → contagem.

Cada câmera roda em sua própria thread. O último quadro anotado fica
disponível em JPEG para o stream MJPEG do painel.
"""

from __future__ import annotations

import logging
import math
import textwrap
import threading
import time
import unicodedata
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

# Paleta do painel (em BGR, como o OpenCV usa)
COLOR_FENCE = (77, 211, 252)  # âmbar  #fcd34d
COLOR_IN = (153, 211, 52)  # verde  #34d399
COLOR_OUT = (133, 113, 251)  # rosa   #fb7185
COLOR_TRACK = (255, 149, 163)  # violeta #a395ff
COLOR_ANCHOR = (238, 211, 34)  # ciano  #22d3ee
COLOR_LABEL_BG = (36, 20, 18)
FONT = cv2.FONT_HERSHEY_DUPLEX


def _label(frame: np.ndarray, text: str, org: tuple[int, int], scale: float, color=(255, 255, 255), bg=None) -> None:
    """Texto sobre uma "pílula" escura semitransparente, legível em qualquer fundo."""
    thickness = max(1, round(scale * 1.6))
    (tw, th), base = cv2.getTextSize(text, FONT, scale, thickness)
    pad = max(4, round(8 * scale))
    x = min(max(org[0], 0), frame.shape[1] - tw - 2 * pad)
    y = min(max(org[1], th + 2 * pad), frame.shape[0])
    x1, y1, x2, y2 = x, y - th - 2 * pad, x + tw + 2 * pad, y + base // 2
    roi = frame[max(y1, 0) : y2, max(x1, 0) : x2]
    if roi.size:
        roi[:] = cv2.addWeighted(roi, 0.35, np.full_like(roi, bg or COLOR_LABEL_BG), 0.65, 0)
    cv2.putText(frame, text, (x + pad, y - pad + base // 2), FONT, scale, color, thickness, cv2.LINE_AA)


def _corners(frame: np.ndarray, bbox, color, thickness: int) -> None:
    """Caixa só com os cantos (visual mais limpo que um retângulo cheio)."""
    x, y, w, h = bbox
    k = max(8, int(min(w, h) * 0.22))
    corners = (((x, y), (1, 1)), ((x + w, y), (-1, 1)), ((x, y + h), (1, -1)), ((x + w, y + h), (-1, -1)))
    for (cx, cy), (dx, dy) in corners:
        cv2.line(frame, (cx, cy), (cx + dx * k, cy), color, thickness, cv2.LINE_AA)
        cv2.line(frame, (cx, cy), (cx, cy + dy * k), color, thickness, cv2.LINE_AA)


@dataclass
class _FenceRuntime:
    config: FenceConfig
    counter: LineCrossingCounter
    a: tuple[int, int]
    b: tuple[int, int]
    flash_until: float = 0.0
    flash_color: tuple[int, int, int] = COLOR_FENCE


@dataclass(frozen=True)
class _Marker:
    """Pessoa rastreada, como a thread de vídeo precisa para desenhar."""

    id: int
    bbox: tuple[int, int, int, int]
    velocity: tuple[float, float]
    seen_at: float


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
        self._pending_cond = threading.Condition()
        self._pending: tuple[np.ndarray, float] | None = None  # quadro mais novo à espera de análise
        self._overlay: list[_Marker] = []
        self._detector_error: str | None = None
        self.video_fps = 0.0
        self.status = "starting"
        self.error: str | None = None
        self.fps = 0.0  # análises por segundo

    # ------------------------------------------------------------- interface
    def stop(self) -> None:
        self._stop_event.set()

    @property
    def stopped(self) -> bool:
        return self._stop_event.is_set()

    def info(self) -> dict:
        return {
            "id": self.camera.id,
            "name": self.camera.name,
            "status": self.status,
            "error": self.error,
            "fps": round(self.fps, 1),
            "video_fps": round(self.video_fps, 1),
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
    # Duas threads por câmera: esta lê a câmera e publica a imagem no ritmo dela; a de
    # análise pega sempre o quadro MAIS RECENTE, detecta, rastreia e conta. Assim uma
    # detecção lenta não trava o vídeo nem acumula atraso.
    def run(self) -> None:
        config = self._store.config
        source: FrameSource = open_source(self.camera.source, self.camera.loop_file, self.camera.max_fps)
        # Webcam/stream ditam o próprio ritmo (read() espera o quadro); arquivo e simulação não.
        live = getattr(source, "live", False)
        read_interval = 0.0 if live else 1.0 / self.camera.max_fps
        show_interval = 1.0 / self.camera.stream_fps if live else 0.0
        quality = [int(cv2.IMWRITE_JPEG_QUALITY), config.server.jpeg_quality]
        analysis = threading.Thread(target=self._analyse, name=f"analysis-{self.camera.id}", daemon=True)
        analysis.start()
        last_shown = float("-inf")
        last_log = time.perf_counter()
        try:
            while not self._stop_event.is_set():
                started = time.perf_counter()
                frame = source.read()
                if frame is None:
                    self.status = "reconnecting"
                    continue
                captured = time.perf_counter()
                if self.status == "reconnecting":
                    self.status = "error" if self._detector_error else "running"
                frame = self._resize(frame)
                self._frame_size = (frame.shape[1], frame.shape[0])
                with self._pending_cond:
                    self._pending = (frame, captured)
                    self._pending_cond.notify()
                # Tolerância de 20%: câmera a 30 fps com limite de 25 não cai para 15.
                if captured - last_shown >= show_interval * 0.8:
                    if last_shown > 0:
                        self.video_fps = 0.9 * self.video_fps + 0.1 / max(captured - last_shown, 1e-6)
                    last_shown = captured
                    self._publish(frame.copy(), captured, quality)
                if captured - last_log > 60:
                    last_log = captured
                    log.info("Câmera %s: vídeo %.0f/s, análise %.0f/s", self.camera.id, self.video_fps, self.fps)
                remaining = read_interval - (time.perf_counter() - started)
                if remaining > 0:
                    self._stop_event.wait(remaining)
        except Exception as exc:  # noqa: BLE001 - registra e mantém o servidor de pé
            log.exception("Erro na câmera %s", self.camera.id)
            self._fail(str(exc))
        finally:
            self._stop_event.set()
            with self._pending_cond:
                self._pending_cond.notify_all()
            analysis.join(timeout=3)
            source.release()
            with self._frame_cond:
                self._frame_cond.notify_all()

    def _analyse(self) -> None:
        config = self._store.config
        detector = None
        try:
            detector = build_detector(self.camera.detector, config)
            self.status = "running"
        except (DetectorError, cv2.error) as exc:
            # Sem detector não há contagem, mas a imagem continua aparecendo (com um
            # aviso), para dar para escolher a webcam e desenhar as cercas.
            self._detector_error = str(exc)
            self._fail(self._detector_error)
        tracker: CentroidTracker | None = None
        size: tuple[int, int] | None = None
        min_interval = 1.0 / self.camera.max_fps
        last_tick = time.perf_counter()
        try:
            while not self._stop_event.is_set():
                with self._pending_cond:
                    self._pending_cond.wait_for(lambda: self._pending is not None or self._stop_event.is_set(), 1.0)
                    pending, self._pending = self._pending, None
                if pending is None:
                    continue
                started = time.perf_counter()
                frame, captured = pending
                h, w = frame.shape[:2]
                diagonal = math.hypot(w, h)
                if tracker is None or size != (w, h):
                    size = (w, h)
                    t = config.tracker
                    tracker = CentroidTracker(
                        t.max_distance_ratio * diagonal,
                        t.max_disappeared,
                        t.min_hits,
                        t.max_lost_seconds,
                        config.yolo.confidence if self.camera.detector in ("yolo", "rknn") else 0.0,
                    )
                    self._fence_version = -1
                self._sync_fences(w, h, diagonal)
                if detector is None:
                    self._stop_event.wait(0.1)
                    continue

                tracker.update(detector.detect(frame), captured)
                self._count(tracker.confirmed(), {t.id for t in tracker.tracks})
                self._overlay = [
                    _Marker(t.id, t.body, t.velocity, t.seen_at) for t in tracker.tracks if t.hits >= tracker.min_hits
                ]

                now = time.perf_counter()
                self.fps = 0.9 * self.fps + 0.1 * (1.0 / max(now - last_tick, 1e-6))
                last_tick = now
                # Folga de meio quadro para não perder o próximo quadro da câmera à toa.
                remaining = min_interval - (now - started) - 0.015
                if remaining > 0:
                    self._stop_event.wait(remaining)
        except Exception as exc:  # noqa: BLE001 - o vídeo segue, com o aviso de que não está contando
            log.exception("Erro na análise da câmera %s", self.camera.id)
            self._detector_error = str(exc)
            self._overlay = []
            self._fail(str(exc))

    def _publish(self, frame: np.ndarray, captured: float, quality: list[int]) -> None:
        """Desenha o resultado mais recente da análise sobre o quadro atual e gera o JPEG."""
        jpegs: dict[str, bytes] = {}
        self._draw_tracks(frame, captured)
        if self._detector_error:  # aparece também no editor de cercas
            self._draw_warning(frame, self._detector_error)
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

    # --------------------------------------------------------------- helpers
    def _fail(self, message: str) -> None:
        self.status, self.error = "error", message
        log.error("Câmera %s: %s", self.camera.id, message)

    def _resize(self, frame: np.ndarray) -> np.ndarray:
        h, w = frame.shape[:2]
        target = self.camera.frame_width
        if w <= target:  # ampliar só gastaria processador, sem ganhar detalhe
            return frame
        return cv2.resize(frame, (target, round(h * target / w)), interpolation=cv2.INTER_AREA)

    def _sync_fences(self, w: int, h: int, diagonal: float) -> None:
        """Recria as cercas quando a configuração muda (versão diferente)."""
        if self._fence_version == self._store.version:
            return
        config = self._store.config
        hysteresis = config.counting.hysteresis_ratio * diagonal
        tolerance = config.counting.end_tolerance_ratio * diagonal
        runtimes = []
        for fence in config.fences_for_camera(self.camera.id):
            a = (fence.p1[0] * w, fence.p1[1] * h)
            b = (fence.p2[0] * w, fence.p2[1] * h)
            inside = 1 if fence.inside_side == "right" else -1
            runtimes.append(
                _FenceRuntime(
                    fence,
                    LineCrossingCounter(a, b, inside, hysteresis, tolerance),
                    (int(a[0]), int(a[1])),
                    (int(b[0]), int(b[1])),
                )
            )
        self._fences = runtimes
        self._fence_version = self._store.version

    def _count(self, confirmed, active_ids: set[int]) -> None:
        now = time.monotonic()
        # O caminho inclui os pontos de antes da confirmação: quem cruza a cerca logo ao
        # aparecer também é contado.
        paths = [(track, track.take_path(self.camera.anchor)) for track in confirmed]
        for runtime in self._fences:
            runtime.counter.retain(active_ids)
            for track, point in ((track, point) for track, path in paths for point in path):
                direction = runtime.counter.update(track.id, point)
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
        if not self._fences:
            return
        now = time.monotonic()
        scale = frame.shape[1] / 960
        config = self._store.config
        # Faixa luminosa semitransparente sob cada cerca.
        glow = frame.copy()
        for runtime in self._fences:
            color = runtime.flash_color if now < runtime.flash_until else COLOR_FENCE
            cv2.line(glow, runtime.a, runtime.b, color, max(10, round(16 * scale)), cv2.LINE_AA)
        cv2.addWeighted(glow, 0.28, frame, 0.72, 0, dst=frame)

        for runtime in self._fences:
            flashing = now < runtime.flash_until
            color = runtime.flash_color if flashing else COLOR_FENCE
            a, b = runtime.a, runtime.b
            cv2.line(frame, a, b, (20, 20, 20), max(4, round(6 * scale)), cv2.LINE_AA)
            cv2.line(frame, a, b, color, max(2, round(3 * scale)), cv2.LINE_AA)
            for p in (a, b):
                cv2.circle(frame, p, max(4, round(6 * scale)), (20, 20, 20), -1, cv2.LINE_AA)
                cv2.circle(frame, p, max(3, round(5 * scale)), color, -1, cv2.LINE_AA)

            # Seta de ENTRADA: normal à direita em coordenadas de imagem = (-dy, dx).
            mx, my = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
            dx, dy = b[0] - a[0], b[1] - a[1]
            length = math.hypot(dx, dy) or 1.0
            nx, ny = -dy / length, dx / length
            if runtime.config.inside_side == "left":
                nx, ny = -nx, -ny
            arrow = 52 * scale
            start_pt = (int(mx + nx * 8 * scale), int(my + ny * 8 * scale))
            tip = (int(mx + nx * arrow), int(my + ny * arrow))
            cv2.arrowedLine(frame, start_pt, tip, (20, 20, 20), max(4, round(7 * scale)), cv2.LINE_AA, tipLength=0.4)
            cv2.arrowedLine(frame, start_pt, tip, COLOR_IN, max(2, round(4 * scale)), cv2.LINE_AA, tipLength=0.4)
            label_scale = 0.42 * scale
            (tw, th), _ = cv2.getTextSize("ENTRADA", FONT, label_scale, max(1, round(label_scale * 1.6)))
            pad = max(4, round(8 * label_scale))
            # Distância até o centro da etiqueta, para ela ficar logo após a ponta, sem cobrir a seta.
            reach = 10 * scale + abs(nx) * (tw / 2 + pad) + abs(ny) * (th / 2 + pad)
            cx, cy = tip[0] + nx * reach, tip[1] + ny * reach
            _label(frame, "ENTRADA", (int(cx - tw / 2 - pad), int(cy + th / 2 + pad)), label_scale, COLOR_IN)

            room = config.room(runtime.config.room_id)
            title = f"{runtime.config.name}  >  {room.name if room else runtime.config.room_id}"
            top = a if a[1] <= b[1] else b
            _label(frame, title, (top[0] - int(20 * scale), top[1] - int(12 * scale)), 0.5 * scale, color)

    def _draw_warning(self, frame: np.ndarray, message: str) -> None:
        """Faixa vermelha no topo: a câmera funciona, mas não está contando."""
        h, w = frame.shape[:2]
        scale = max(w / 960, 0.5)
        # O OpenCV não desenha acentos: "não" -> "nao".
        message = unicodedata.normalize("NFKD", message).encode("ascii", "ignore").decode("ascii")
        lines = textwrap.wrap("SEM CONTAGEM: " + message, 72)[:4]
        line_h = int(26 * scale)
        cv2.rectangle(frame, (0, 0), (w, line_h * len(lines) + int(10 * scale)), (40, 40, 200), -1)
        for i, text in enumerate(lines):
            cv2.putText(frame, text, (int(10 * scale), line_h * (i + 1)), cv2.FONT_HERSHEY_SIMPLEX,
                        0.55 * scale, (255, 255, 255), max(1, int(scale)), cv2.LINE_AA)

    def _draw_tracks(self, frame: np.ndarray, captured: float) -> None:
        scale = frame.shape[1] / 960
        for track in self._overlay:
            age = captured - track.seen_at
            if age > 0.4:  # falhas curtas de detecção não fazem a bolinha piscar
                continue
            # A análise é de um quadro um pouco mais antigo: adianta a marca pela velocidade.
            lead = min(max(age, 0.0), 0.25)
            x, y, w, h = track.bbox
            x, y = int(x + track.velocity[0] * lead), int(y + track.velocity[1] * lead)
            h = max(min(h, frame.shape[0] - 1 - y), 1)
            _corners(frame, (x, y, w, h), COLOR_TRACK, max(2, round(2 * scale)))
            ball = (x + w // 2, y + h if self.camera.anchor == "bottom" else y + h // 2)
            cv2.circle(frame, ball, max(8, round(14 * scale)), (20, 20, 20), -1, cv2.LINE_AA)
            cv2.circle(frame, ball, max(6, round(11 * scale)), COLOR_ANCHOR, -1, cv2.LINE_AA)
            _label(frame, f"#{track.id}", (x, y - int(4 * scale)), 0.42 * scale, (255, 255, 255), (90, 40, 60))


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

    def restart(self, camera_id: str) -> None:
        """Reabre a câmera com a configuração atual (ex.: depois de trocar a fonte)."""
        old = self.workers.pop(camera_id, None)
        if old is not None:
            old.stop()
            old.join(timeout=5)
        camera = next((c for c in self._store.config.cameras if c.id == camera_id), None)
        if camera is not None and camera.enabled:
            worker = CameraWorker(camera, self._store, self._service)
            self.workers[camera_id] = worker
            worker.start()
