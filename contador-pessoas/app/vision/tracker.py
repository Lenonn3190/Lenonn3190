"""Rastreador por centróide com predição de velocidade e associação gulosa.

Simples, rápido e sem dependências além do NumPy. Suficiente para contagem em
portas/corredores, onde as pessoas se movem pouco entre quadros consecutivos.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field

import numpy as np

from app.vision.detectors import Detection


@dataclass
class Track:
    id: int
    bbox: tuple[int, int, int, int]
    hits: int = 1
    disappeared: int = 0
    history: deque = field(default_factory=lambda: deque(maxlen=30))
    velocity: tuple[float, float] = (0.0, 0.0)

    def predicted(self) -> tuple[float, float]:
        """Posição esperada no próximo quadro (modelo de velocidade constante).

        Ajuda a manter o ID quando duas pessoas se cruzam ou a detecção falha
        por alguns quadros.
        """
        cx, cy = self.center
        steps = self.disappeared + 1
        return (cx + self.velocity[0] * steps, cy + self.velocity[1] * steps)

    def move_to(self, bbox: tuple[int, int, int, int]) -> None:
        old_x, old_y = self.center
        steps = self.disappeared + 1
        self.bbox = bbox
        new_x, new_y = self.center
        vx, vy = (new_x - old_x) / steps, (new_y - old_y) / steps
        self.velocity = (0.6 * self.velocity[0] + 0.4 * vx, 0.6 * self.velocity[1] + 0.4 * vy)
        self.hits += 1
        self.disappeared = 0
        self.history.append(self.center)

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


class CentroidTracker:
    def __init__(self, max_distance: float, max_disappeared: int, min_hits: int) -> None:
        self.max_distance = max_distance
        self.max_disappeared = max_disappeared
        self.min_hits = min_hits
        self._tracks: dict[int, Track] = {}
        self._next_id = 1

    @property
    def tracks(self) -> list[Track]:
        return list(self._tracks.values())

    def confirmed(self) -> list[Track]:
        """Trilhas estáveis e vistas no quadro atual."""
        return [t for t in self._tracks.values() if t.hits >= self.min_hits and t.disappeared == 0]

    def update(self, detections: list[Detection]) -> list[Track]:
        if not self._tracks:
            for det in detections:
                self._register(det)
            return self.tracks

        track_ids = list(self._tracks)
        if detections:
            track_centers = np.array([self._tracks[t].predicted() for t in track_ids], dtype=np.float32)
            det_centers = np.array([d.center for d in detections], dtype=np.float32)
            distances = np.linalg.norm(track_centers[:, None, :] - det_centers[None, :, :], axis=2)
            # Associação gulosa: menores distâncias primeiro.
            order = np.dstack(np.unravel_index(np.argsort(distances, axis=None), distances.shape))[0]
        else:
            distances = np.empty((len(track_ids), 0))
            order = []

        used_tracks: set[int] = set()
        used_dets: set[int] = set()
        for ti, di in order:
            if ti in used_tracks or di in used_dets:
                continue
            if distances[ti, di] > self.max_distance:
                break  # ordenado: o resto é ainda mais distante
            self._tracks[track_ids[ti]].move_to(detections[di].bbox)
            used_tracks.add(ti)
            used_dets.add(di)

        for ti, tid in enumerate(track_ids):
            if ti in used_tracks:
                continue
            track = self._tracks[tid]
            track.disappeared += 1
            if track.disappeared > self.max_disappeared:
                del self._tracks[tid]

        for di, det in enumerate(detections):
            if di not in used_dets:
                self._register(det)
        return self.tracks

    def _register(self, det: Detection) -> None:
        track = Track(id=self._next_id, bbox=det.bbox)
        track.history.append(track.center)
        self._tracks[track.id] = track
        self._next_id += 1
