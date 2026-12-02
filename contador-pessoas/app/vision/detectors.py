"""Detectores de pessoas baseados em OpenCV.

* ``yolo``  – rede YOLO (v5/v8/v11) exportada para ONNX, executada pelo
  ``cv2.dnn``. Melhor precisão; recomendada para câmeras em ângulo.
* ``mog2``  – subtração de fundo + contornos. Não precisa de modelo; funciona
  bem com câmera de teto (vista de cima) e fundo estável.
* ``hog``   – detector HOG+SVM clássico. Só existe no OpenCV 4.x.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import cv2
import numpy as np

log = logging.getLogger(__name__)

PERSON_CLASS_ID = 0  # COCO


@dataclass(frozen=True)
class Detection:
    bbox: tuple[int, int, int, int]  # x, y, w, h (pixels)
    score: float = 1.0

    @property
    def center(self) -> tuple[float, float]:
        x, y, w, h = self.bbox
        return (x + w / 2.0, y + h / 2.0)


class Detector(Protocol):
    def detect(self, frame: np.ndarray) -> list[Detection]: ...


class DetectorError(RuntimeError):
    pass


# --------------------------------------------------------------------------- MOG2
class Mog2Detector:
    def __init__(self, history: int, var_threshold: float, min_area_ratio: float, max_area_ratio: float) -> None:
        self._subtractor = cv2.createBackgroundSubtractorMOG2(
            history=history, varThreshold=var_threshold, detectShadows=True
        )
        self._min_ratio = min_area_ratio
        self._max_ratio = max_area_ratio
        self._open = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
        self._close = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (15, 15))

    def detect(self, frame: np.ndarray) -> list[Detection]:
        mask = self._subtractor.apply(frame)
        # Sombras são marcadas com 127: descartamos.
        _, mask = cv2.threshold(mask, 200, 255, cv2.THRESH_BINARY)
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, self._open)
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, self._close)
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        frame_area = frame.shape[0] * frame.shape[1]
        min_area, max_area = frame_area * self._min_ratio, frame_area * self._max_ratio
        detections = []
        for contour in contours:
            area = cv2.contourArea(contour)
            if min_area <= area <= max_area:
                x, y, w, h = cv2.boundingRect(contour)
                detections.append(Detection((int(x), int(y), int(w), int(h)), 1.0))
        return detections


# --------------------------------------------------------------------------- YOLO
def letterbox(frame: np.ndarray, size: int) -> tuple[np.ndarray, float, tuple[int, int]]:
    """Redimensiona mantendo proporção e completa com cinza até ``size``×``size``."""
    h, w = frame.shape[:2]
    ratio = min(size / w, size / h)
    new_w, new_h = round(w * ratio), round(h * ratio)
    resized = cv2.resize(frame, (new_w, new_h), interpolation=cv2.INTER_LINEAR)
    pad_x, pad_y = (size - new_w) // 2, (size - new_h) // 2
    canvas = np.full((size, size, 3), 114, dtype=np.uint8)
    canvas[pad_y : pad_y + new_h, pad_x : pad_x + new_w] = resized
    return canvas, ratio, (pad_x, pad_y)


def parse_yolo_output(
    output: np.ndarray,
    confidence: float,
    nms_threshold: float,
    ratio: float,
    pad: tuple[int, int],
    frame_shape: tuple[int, int],
    layout: str = "v8",
) -> list[Detection]:
    """Converte a saída bruta da YOLO em detecções de pessoa no quadro original.

    * ``v8`` (também v11): ``(1, 4 + C, N)`` — sem objectness.
    * ``v5``:              ``(1, N, 5 + C)`` — objectness na coluna 4.
    """
    out = output[0] if output.ndim == 3 else output
    if layout == "v5":
        scores = out[:, 4] * out[:, 5 + PERSON_CLASS_ID]
    else:
        out = out.T  # (4 + C, N) -> (N, 4 + C)
        scores = out[:, 4 + PERSON_CLASS_ID]

    keep = scores >= confidence
    if not np.any(keep):
        return []
    boxes_cxcywh = out[keep, :4]
    scores = scores[keep]

    pad_x, pad_y = pad
    frame_h, frame_w = frame_shape
    boxes = []
    for cx, cy, bw, bh in boxes_cxcywh:
        x = (cx - bw / 2 - pad_x) / ratio
        y = (cy - bh / 2 - pad_y) / ratio
        w, h = bw / ratio, bh / ratio
        x, y = max(0.0, x), max(0.0, y)
        w, h = min(w, frame_w - x), min(h, frame_h - y)
        boxes.append([int(x), int(y), int(w), int(h)])

    indices = cv2.dnn.NMSBoxes(boxes, scores.astype(float).tolist(), confidence, nms_threshold)
    return [Detection(tuple(boxes[i]), float(scores[i])) for i in np.array(indices).flatten()]


class YoloOnnxDetector:
    def __init__(
        self, model_path: str, input_size: int, confidence: float, nms_threshold: float, layout: str = "v8"
    ) -> None:
        path = Path(model_path)
        if not path.exists():
            raise DetectorError(
                f"Modelo YOLO não encontrado em '{model_path}'. Veja o README (seção 'Modelo YOLO') "
                "ou use detector: mog2."
            )
        self._net = cv2.dnn.readNet(str(path))
        self._size = input_size
        self._confidence = confidence
        self._nms = nms_threshold
        self._layout = layout

    def detect(self, frame: np.ndarray) -> list[Detection]:
        image, ratio, pad = letterbox(frame, self._size)
        blob = cv2.dnn.blobFromImage(image, 1 / 255.0, (self._size, self._size), swapRB=True, crop=False)
        self._net.setInput(blob)
        output = self._net.forward()
        return parse_yolo_output(output, self._confidence, self._nms, ratio, pad, frame.shape[:2], self._layout)


# --------------------------------------------------------------------------- HOG
class HogDetector:
    def __init__(self) -> None:
        if not hasattr(cv2, "HOGDescriptor"):
            raise DetectorError("HOG não está disponível nesta versão do OpenCV (removido no 5.x). Use yolo ou mog2.")
        self._hog = cv2.HOGDescriptor()
        self._hog.setSVMDetector(cv2.HOGDescriptor_getDefaultPeopleDetector())

    def detect(self, frame: np.ndarray) -> list[Detection]:
        rects, weights = self._hog.detectMultiScale(frame, winStride=(8, 8), padding=(8, 8), scale=1.05)
        if len(rects) == 0:
            return []
        scores = [float(w) for w in np.ravel(weights)]
        boxes = [[int(v) for v in r] for r in rects]
        indices = cv2.dnn.NMSBoxes(boxes, scores, 0.3, 0.45)
        return [Detection(tuple(boxes[i]), scores[i]) for i in np.array(indices).flatten()]


def build_detector(kind: str, config) -> Detector:
    """Fábrica de detectores a partir de ``AppConfig``."""
    if kind == "yolo":
        y = config.yolo
        return YoloOnnxDetector(y.model_path, y.input_size, y.confidence, y.nms_threshold, y.layout)
    if kind == "mog2":
        m = config.mog2
        return Mog2Detector(m.history, m.var_threshold, m.min_area_ratio, m.max_area_ratio)
    if kind == "hog":
        return HogDetector()
    raise DetectorError(f"Detector desconhecido: {kind}")
