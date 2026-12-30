"""Rastreador por centróide com predição de velocidade e associação gulosa.

Simples, rápido e sem dependências além do NumPy. Suficiente para contagem em
portas/corredores, onde as pessoas se movem pouco entre quadros consecutivos.
"""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass, field
from typing import ClassVar

import numpy as np

from app.vision.detectors import Detection


@dataclass
class Track:
    id: int
    bbox: tuple[int, int, int, int]
    hits: int = 1
    disappeared: int = 0
    history: deque = field(default_factory=lambda: deque(maxlen=30))
    velocity: tuple[float, float] = (0.0, 0.0)  # px por unidade de tempo
    seen_at: float = 0.0
    # Caixas ainda não conferidas contra as cercas (inclui as anteriores à confirmação).
    pending: list = field(default_factory=list)
    height: float = 0.0  # altura de referência (ver ``_full_body``)

    # Quanto a altura de referência pode encolher por segundo (pessoa se afastando).
    SHRINK_PER_SECOND: ClassVar[float] = 0.45

    def __post_init__(self) -> None:
        self.height = float(self.bbox[3])

    def _full_body(self, bbox: tuple[int, int, int, int], dt: float) -> tuple[int, int, int, float]:
        """Caixa com os pés no lugar mesmo quando as pernas somem por instantes.

        Se a detecção "perde" as pernas, a base da caixa pula para a cintura e a pessoa
        parece ter mudado de lado da cerca. A cabeça continua no lugar, então medimos os
        pés a partir dela com a altura recente.
        """
        x, y, w, h = bbox
        self.height = max(float(h), self.height * math.exp(-self.SHRINK_PER_SECOND * dt))
        return (x, y, w, self.height)

    def predicted(self, now: float) -> tuple[float, float]:
        """Posição esperada no instante ``now`` (modelo de velocidade constante).

        Ajuda a manter o ID quando duas pessoas se cruzam ou a detecção falha
        por alguns quadros.
        """
        cx, cy = self.center
        dt = now - self.seen_at
        return (cx + self.velocity[0] * dt, cy + self.velocity[1] * dt)

    def move_to(self, bbox: tuple[int, int, int, int], now: float) -> None:
        old_x, old_y = self.center
        dt = max(now - self.seen_at, 1e-6)
        self.bbox = bbox
        self.seen_at = now
        self.pending.append(self._full_body(bbox, dt))
        new_x, new_y = self.center
        vx, vy = (new_x - old_x) / dt, (new_y - old_y) / dt
        self.velocity = (0.6 * self.velocity[0] + 0.4 * vx, 0.6 * self.velocity[1] + 0.4 * vy)
        self.hits += 1
        self.disappeared = 0
        self.history.append(self.center)

    @property
    def body(self) -> tuple[int, int, int, int]:
        """Caixa para desenhar, com os pés estabilizados (os mesmos usados na contagem)."""
        x, y, w, _ = self.bbox
        return (x, y, w, round(self.height))

    @property
    def center(self) -> tuple[float, float]:
        x, y, w, h = self.bbox
        return (x + w / 2.0, y + h / 2.0)

    @property
    def bottom(self) -> tuple[float, float]:
        x, y, w, h = self.bbox
        return (x + w / 2.0, float(y + h))

    def anchor(self, kind: str) -> tuple[float, float]:
        return self.bottom if kind == "bottom" else self.center

    def take_path(self, kind: str) -> list[tuple[float, float]]:
        """Pontos percorridos desde a última chamada, do mais antigo ao mais novo."""
        path = [(x + w / 2.0, float(y + h) if kind == "bottom" else y + h / 2.0) for x, y, w, h in self.pending]
        self.pending.clear()
        return path


class CentroidTracker:
    """``update`` recebe o instante do quadro em segundos; sem ele, cada chamada vale 1."""

    # Intervalo entre análises para o qual ``max_distance`` foi pensado. Com análises
    # mais espaçadas (ou depois de uma falha) a pessoa pode ter andado mais.
    NOMINAL_INTERVAL = 0.12
    MAX_REACH = 2.0

    def __init__(
        self,
        max_distance: float,
        max_disappeared: int,
        min_hits: int,
        max_lost_seconds: float = 0.0,
        high_score: float = 0.0,
    ) -> None:
        self.max_distance = max_distance
        self.max_disappeared = max_disappeared
        self.min_hits = min_hits
        self.max_lost_seconds = max_lost_seconds
        self.high_score = high_score
        self._tracks: dict[int, Track] = {}
        self._next_id = 1
        self._now = 0.0

    @property
    def tracks(self) -> list[Track]:
        return list(self._tracks.values())

    def confirmed(self) -> list[Track]:
        """Trilhas estáveis e vistas no quadro atual."""
        return [t for t in self._tracks.values() if t.hits >= self.min_hits and t.disappeared == 0]

    def update(self, detections: list[Detection], now: float | None = None) -> list[Track]:
        timed = now is not None
        self._now = now if timed else self._now + 1.0
        strong = [d for d in detections if d.score >= self.high_score]
        weak = [d for d in detections if d.score < self.high_score]

        waiting = list(self._tracks.values())
        waiting, new = self._associate(waiting, strong, timed)
        # Segunda chance: quem ficou sem par pode estar em uma detecção fraca (pessoa
        # meio encoberta, borrada pelo movimento ou cortada na borda).
        waiting, _ = self._associate([t for t in waiting if t.hits >= self.min_hits], weak, timed, waiting)

        for track in waiting:
            track.disappeared += 1
            lost_for = self._now - track.seen_at if timed else float("inf")
            if track.disappeared > self.max_disappeared and lost_for > self.max_lost_seconds:
                del self._tracks[track.id]
        for det in new:
            self._register(det)
        return self.tracks

    def _associate(self, tracks, detections, timed, everyone=None):
        """Associação gulosa (menores distâncias primeiro). Devolve quem sobrou de cada lado."""
        everyone = tracks if everyone is None else everyone
        if not tracks or not detections:
            return everyone, detections
        predicted = np.array([t.predicted(self._now) for t in tracks], dtype=np.float32)
        centers = np.array([d.center for d in detections], dtype=np.float32)
        distances = np.linalg.norm(predicted[:, None, :] - centers[None, :, :], axis=2)
        used_tracks: set[int] = set()
        used_dets: set[int] = set()
        for flat in np.argsort(distances, axis=None):
            ti, di = divmod(int(flat), len(detections))
            if ti in used_tracks or di in used_dets:
                continue
            track, det, distance = tracks[ti], detections[di], distances[ti, di]
            if not self._plausible(track, det, distance, timed):
                continue
            track.move_to(det.bbox, self._now)
            used_tracks.add(ti)
            used_dets.add(di)
        matched = {tracks[ti].id for ti in used_tracks}
        return [t for t in everyone if t.id not in matched], [d for i, d in enumerate(detections) if i not in used_dets]

    def _plausible(self, track: Track, det: Detection, distance: float, timed: bool) -> bool:
        """A mesma pessoa não dobra de tamanho; e só pode ter ido mais longe se passou mais tempo."""
        ratio = max(det.bbox[3], 1) / max(track.bbox[3], 1)
        if distance <= self.max_distance:
            return 0.45 <= ratio <= 2.2
        reach = min((self._now - track.seen_at) / self.NOMINAL_INTERVAL, self.MAX_REACH) if timed else 1.0
        return distance <= self.max_distance * reach and 0.6 <= ratio <= 1.7

    def _register(self, det: Detection) -> None:
        track = Track(id=self._next_id, bbox=det.bbox, seen_at=self._now, pending=[det.bbox])
        track.history.append(track.center)
        self._tracks[track.id] = track
        self._next_id += 1
