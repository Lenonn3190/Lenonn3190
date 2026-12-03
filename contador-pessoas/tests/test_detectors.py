import numpy as np
import pytest

from app.vision.detectors import (
    DetectorError,
    RknnDetector,
    YoloOnnxDetector,
    decode_yolov8_heads,
    letterbox,
    parse_yolo_output,
)


def test_letterbox_keeps_aspect_ratio():
    frame = np.zeros((480, 960, 3), dtype=np.uint8)
    image, ratio, (pad_x, pad_y) = letterbox(frame, 640)
    assert image.shape == (640, 640, 3)
    assert ratio == pytest.approx(640 / 960)
    assert pad_x == 0 and pad_y == (640 - 320) // 2


def _yolov8_output(boxes):
    """Monta um tensor (1, 84, N) como o da YOLOv8: cx, cy, w, h, 80 classes."""
    out = np.zeros((1, 84, len(boxes)), dtype=np.float32)
    for i, (cx, cy, w, h, cls, score) in enumerate(boxes):
        out[0, :4, i] = (cx, cy, w, h)
        out[0, 4 + cls, i] = score
    return out


def test_parse_yolov8_keeps_only_people_and_maps_back():
    output = _yolov8_output(
        [
            (320, 320, 100, 200, 0, 0.9),  # pessoa
            (100, 100, 50, 50, 2, 0.95),  # carro: descartado
            (322, 321, 100, 200, 0, 0.6),  # duplicata da pessoa: NMS
        ]
    )
    # Quadro original 1280x640 → ratio 0.5, pad_y 160
    dets = parse_yolo_output(output, 0.4, 0.45, ratio=0.5, pad=(0, 160), frame_shape=(640, 1280))
    assert len(dets) == 1
    x, y, w, h = dets[0].bbox
    assert (x, y, w, h) == (540, 120, 200, 400)
    assert dets[0].score == pytest.approx(0.9)


def test_parse_yolov5_layout():
    out = np.zeros((1, 3, 85), dtype=np.float32)
    out[0, 0, :4] = (100, 100, 40, 80)
    out[0, 0, 4] = 0.9  # objectness
    out[0, 0, 5] = 0.9  # pessoa
    dets = parse_yolo_output(out, 0.5, 0.45, ratio=1.0, pad=(0, 0), frame_shape=(640, 640), layout="v5")
    assert len(dets) == 1


def test_missing_model_gives_clear_error(tmp_path):
    with pytest.raises(DetectorError, match="não encontrado"):
        YoloOnnxDetector(str(tmp_path / "nao-existe.onnx"), 640, 0.4, 0.45)


def test_decode_yolov8_heads_rebuilds_box_and_score():
    # Entrada 64 px: escalas 8x8 (stride 8), 4x4 (16) e 2x2 (32); 2 classes.
    size, reg, classes = 64, 16, 2
    heads = []
    for cells in (8, 4, 2):
        box = np.full((1, 4 * reg, cells, cells), -20.0, dtype=np.float32)
        box[0, [k * reg for k in range(4)]] = 20.0  # distância 0 por padrão
        cls = np.full((1, classes, cells, cells), -20.0, dtype=np.float32)
        heads += [box, cls]
    # Célula (linha 1, coluna 2) da escala stride 8: centro (20, 12) px.
    # Distâncias esquerda/cima/direita/baixo = 1/1/1/2 células -> x 12..28, y 4..28.
    box = heads[0]
    for k, d in enumerate((1, 1, 1, 2)):
        box[0, k * reg : (k + 1) * reg, 1, 2] = -20.0
        box[0, k * reg + d, 1, 2] = 20.0
    heads[1][0, 0, 1, 2] = 4.0  # pessoa, sigmoid(4) ~ 0.98

    out = decode_yolov8_heads(heads, size)
    assert out.shape == (1, 4 + classes, 64 + 16 + 4)
    best = int(out[0, 4].argmax())
    np.testing.assert_allclose(out[0, :4, best], [20, 16, 16, 24], atol=1e-3)
    assert out[0, 4, best] == pytest.approx(0.982, abs=1e-3)
    dets = parse_yolo_output(out, 0.5, 0.45, 1.0, (0, 0), (64, 64), "v8")
    assert [d.bbox for d in dets] == [(12, 4, 16, 24)]


def test_rknn_without_runtime_gives_clear_error(tmp_path):
    with pytest.raises(DetectorError, match="rknn-toolkit-lite2"):
        RknnDetector(str(tmp_path / "m.rknn"), 640, 0.4, 0.45)
