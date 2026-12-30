"""Fontes de vídeo: webcam, stream (RTSP/HTTP), arquivo ou cena simulada."""

from __future__ import annotations

import logging
import math
import random
import sys
import time
from dataclasses import dataclass
from typing import Protocol

import cv2
import numpy as np

log = logging.getLogger(__name__)


class FrameSource(Protocol):
    def read(self) -> np.ndarray | None: ...
    def release(self) -> None: ...


class OpenCVSource:
    """Wrapper de ``cv2.VideoCapture`` com reconexão automática.

    * Arquivos: volta ao início quando acaba (se ``loop``).
    * Streams/webcam: tenta reabrir com backoff exponencial (até 30 s).
    """

    def __init__(self, source: str, loop: bool = True) -> None:
        self._source: int | str = int(source) if source.isdigit() else source
        self._is_file = isinstance(self._source, str) and "://" not in self._source
        self.live = not self._is_file  # read() espera o próximo quadro da câmera
        self._loop = loop
        self._cap: cv2.VideoCapture | None = None
        self._backoff = 1.0
        self._open()

    def _open(self) -> None:
        if isinstance(self._source, int) and sys.platform == "win32":
            # No Windows o backend padrão (MSMF) costuma demorar ou falhar com webcams USB;
            # o DirectShow abre mais rápido e é mais compatível.
            self._cap = cv2.VideoCapture(self._source, cv2.CAP_DSHOW)
            if not self._cap.isOpened():
                self._cap = cv2.VideoCapture(self._source)
        else:
            self._cap = cv2.VideoCapture(self._source)
        if not self._cap.isOpened():
            log.warning("Não foi possível abrir a fonte %r", self._source)

    def read(self) -> np.ndarray | None:
        if self._cap is not None and self._cap.isOpened():
            ok, frame = self._cap.read()
            if ok:
                self._backoff = 1.0
                return frame
            if self._is_file and self._loop:
                self._cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                ok, frame = self._cap.read()
                if ok:
                    return frame
        log.warning("Falha de leitura em %r; reconectando em %.0fs", self._source, self._backoff)
        self.release()
        time.sleep(self._backoff)
        self._backoff = min(self._backoff * 2, 30.0)
        self._open()
        return None

    def release(self) -> None:
        if self._cap is not None:
            self._cap.release()
            self._cap = None


@dataclass
class _Walker:
    x: float
    y: float
    vx: float
    vy: float
    color: tuple[int, int, int]
    radius: int


class SyntheticSource:
    """Cena simulada vista de cima: pessoas atravessando uma porta.

    Serve para demonstrar e testar o sistema sem câmera. A "porta" fica no
    centro do quadro; os pedestres andam na horizontal nos dois sentidos.
    """

    def __init__(self, width: int = 960, height: int = 540, fps: float = 15.0, seed: int = 7) -> None:
        self.width, self.height, self.fps = width, height, fps
        self._rng = random.Random(seed)
        self._walkers: list[_Walker] = []
        self._frame_idx = 0
        self.max_walkers = 4
        self.true_in = 0
        self.true_out = 0
        self._background = self._make_background()

    def _make_background(self) -> np.ndarray:
        bg = np.full((self.height, self.width, 3), (58, 52, 46), dtype=np.uint8)
        # Piso quadriculado sutil
        for x in range(0, self.width, 60):
            cv2.line(bg, (x, 0), (x, self.height), (66, 60, 54), 1)
        for y in range(0, self.height, 60):
            cv2.line(bg, (0, y), (self.width, y), (66, 60, 54), 1)
        # Paredes com a abertura da porta no meio
        wall_x = self.width // 2
        door_top, door_bottom = int(self.height * 0.22), int(self.height * 0.78)
        cv2.rectangle(bg, (wall_x - 8, 0), (wall_x + 8, door_top), (90, 84, 78), -1)
        cv2.rectangle(bg, (wall_x - 8, door_bottom), (wall_x + 8, self.height), (90, 84, 78), -1)
        cv2.putText(bg, "FORA", (40, 40), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (120, 114, 108), 2)
        cv2.putText(bg, "SALA", (self.width - 110, 40), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (120, 114, 108), 2)
        return bg

    def _spawn(self) -> None:
        going_in = self._rng.random() < 0.62  # mais entradas que saídas
        speed = self._rng.uniform(3.0, 6.0) * (15.0 / self.fps)
        y = self._rng.uniform(self.height * 0.3, self.height * 0.7)
        x = -30.0 if going_in else self.width + 30.0
        color = tuple(self._rng.randint(120, 255) for _ in range(3))
        self._walkers.append(
            _Walker(x, y, speed if going_in else -speed, self._rng.uniform(-0.4, 0.4), color, self._rng.randint(20, 28))
        )

    def read(self) -> np.ndarray | None:
        self._frame_idx += 1
        if self._rng.random() < 0.035 * (15.0 / self.fps) and len(self._walkers) < self.max_walkers:
            self._spawn()
        frame = self._background.copy()
        alive = []
        for w in self._walkers:
            w.x += w.vx
            w.y = min(max(w.y + w.vy + math.sin(self._frame_idx / 6.0) * 0.6, 60), self.height - 60)
            if -60 <= w.x <= self.width + 60:
                alive.append(w)
                center = (int(w.x), int(w.y))
                cv2.ellipse(frame, center, (w.radius, int(w.radius * 1.3)), 0, 0, 360, w.color, -1)
                cv2.circle(frame, center, int(w.radius * 0.55), tuple(int(c * 0.6) for c in w.color), -1)
        for w in alive:  # gabarito para testes: quem cruzou o meio do quadro
            mid = self.width / 2
            if (w.x - w.vx) < mid <= w.x:
                self.true_in += 1
            elif (w.x - w.vx) >= mid > w.x:
                self.true_out += 1
        self._walkers = alive
        noise = np.random.default_rng(self._frame_idx).integers(0, 6, frame.shape, dtype=np.uint8)
        return cv2.add(frame, noise)

    def release(self) -> None:
        self._walkers.clear()


def open_source(source: str, loop_file: bool = True, fps: float = 15.0) -> FrameSource:
    if source.strip().lower() == "synthetic":
        return SyntheticSource(fps=fps)
    return OpenCVSource(source, loop=loop_file)
