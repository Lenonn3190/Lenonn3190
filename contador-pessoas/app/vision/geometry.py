"""Geometria de cercas virtuais e detecção de cruzamento com histerese.

Este módulo é puro (sem OpenCV) para ser fácil de testar.

Convenção: coordenadas de imagem (x para a direita, y para baixo). Para o vetor
p1→p2, o produto vetorial positivo indica o lado DIREITO de quem olha de p1
para p2 na tela.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from enum import Enum

Point = tuple[float, float]


class Direction(str, Enum):  # str+Enum (não StrEnum) para rodar no Python 3.10
    IN = "in"
    OUT = "out"


def cross(o: Point, a: Point, b: Point) -> float:
    """Produto vetorial (a - o) x (b - o)."""
    return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])


def signed_distance(p: Point, a: Point, b: Point) -> float:
    """Distância com sinal de ``p`` à reta ab. Positivo = lado direito."""
    length = math.hypot(b[0] - a[0], b[1] - a[1])
    if length == 0:
        return 0.0
    return cross(a, b, p) / length


def _on_segment(p: Point, q: Point, r: Point) -> bool:
    return min(p[0], r[0]) <= q[0] <= max(p[0], r[0]) and min(p[1], r[1]) <= q[1] <= max(p[1], r[1])


def segments_intersect(p1: Point, p2: Point, q1: Point, q2: Point) -> bool:
    """True se os segmentos p1p2 e q1q2 se tocam (inclui casos colineares)."""
    d1 = cross(q1, q2, p1)
    d2 = cross(q1, q2, p2)
    d3 = cross(p1, p2, q1)
    d4 = cross(p1, p2, q2)
    if ((d1 > 0 > d2) or (d1 < 0 < d2)) and ((d3 > 0 > d4) or (d3 < 0 < d4)):
        return True
    return (
        (d1 == 0 and _on_segment(q1, p1, q2))
        or (d2 == 0 and _on_segment(q1, p2, q2))
        or (d3 == 0 and _on_segment(p1, q1, p2))
        or (d4 == 0 and _on_segment(p1, q2, p2))
    )


@dataclass
class _TrackSide:
    side: int  # +1 direita, -1 esquerda
    point: Point  # último ponto em que o lado foi confirmado (fora da zona morta)


@dataclass
class LineCrossingCounter:
    """Detecta cruzamentos de trilhas por um segmento, com zona morta.

    A trilha só "troca de lado" quando sai da zona morta (``hysteresis`` px)
    do outro lado. O cruzamento só vale se o trajeto entre o último ponto
    confirmado e o atual intercepta o *segmento* (não a reta infinita), então
    pessoas passando ao lado da porta não são contadas.
    """

    a: Point
    b: Point
    inside_side: int  # +1 (direita) ou -1 (esquerda)
    hysteresis: float = 0.0
    end_tolerance: float = 0.0  # px acrescentados a cada ponta da cerca
    _states: dict[int, _TrackSide] = field(default_factory=dict, init=False, repr=False)

    def _reach(self) -> tuple[Point, Point]:
        """Segmento que vale para a contagem: a cerca mais a tolerância nas pontas."""
        dx, dy = self.b[0] - self.a[0], self.b[1] - self.a[1]
        k = self.end_tolerance / (math.hypot(dx, dy) or 1.0)
        return (self.a[0] - dx * k, self.a[1] - dy * k), (self.b[0] + dx * k, self.b[1] + dy * k)

    def update(self, track_id: int, point: Point) -> Direction | None:
        distance = signed_distance(point, self.a, self.b)
        side = 1 if distance > 0 else -1
        previous = self._states.get(track_id)
        if abs(distance) <= self.hysteresis:
            if previous is None and distance != 0:
                # Apareceu já em cima da cerca (saiu de trás da porta, por exemplo):
                # guarda de que lado surgiu, senão a passagem dela nunca seria contada.
                self._states[track_id] = _TrackSide(side, point)
            return None  # na zona morta: aguarda definição
        self._states[track_id] = _TrackSide(side, point)
        if previous is None or previous.side == side:
            return None
        if not segments_intersect(previous.point, point, *self._reach()):
            return None  # trocou de lado passando fora da cerca
        return Direction.IN if side == self.inside_side else Direction.OUT

    def forget(self, track_id: int) -> None:
        self._states.pop(track_id, None)

    def retain(self, active_ids: set[int]) -> None:
        for tid in list(self._states):
            if tid not in active_ids:
                del self._states[tid]
