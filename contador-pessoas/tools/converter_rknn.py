"""Converte uma YOLOv8 ONNX em modelo .rknn para a NPU do Rockchip (Orange Pi 3B = rk3566).

Roda num PC Linux x86_64 (ou WSL2) com Python 3.8–3.12 e ``rknn-toolkit2``:

    pip install rknn-toolkit2 "setuptools<81" onnx opencv-python-headless numpy pydantic pyyaml
    python tools/converter_rknn.py models/yolov8n.onnx --alvo rk3566 --tamanho 640

A cabeça da YOLOv8 é cortada antes da DFL (o compilador da Rockchip não aceita
esse trecho); o detector ``rknn`` refaz a decodificação em NumPy. Com
``--imagem`` a conversão é conferida no simulador contra o ONNX original.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def cortar_cabeca(origem: Path, destino: Path) -> None:
    import onnx
    from onnx.utils import Extractor

    modelo = onnx.load(str(origem))
    convs = {n.name: n.output[0] for n in modelo.graph.node if n.op_type == "Conv"}
    saidas = []
    for escala in range(3):
        for ramo in ("cv2", "cv3"):  # cv2 = caixas (DFL), cv3 = classes
            nome = next((k for k in convs if k.endswith(f"/{ramo}.{escala}/{ramo}.{escala}.2/Conv")), None)
            if nome is None:
                raise SystemExit("Não parece uma YOLOv8/YOLO11 exportada pelo ultralytics (cabeça não encontrada).")
            saidas.append(convs[nome])
    entrada = modelo.graph.input[0].name
    onnx.save(Extractor(modelo).extract_model([entrada], saidas), str(destino))


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("onnx", type=Path)
    p.add_argument("--alvo", default="rk3566", help="rk3566 (Orange Pi 3B), rk3568, rk3588 (Orange Pi 5)...")
    p.add_argument("--tamanho", type=int, default=640, help="tamanho de entrada usado na exportação")
    p.add_argument("--saida", type=Path)
    p.add_argument("--imagem", type=Path, help="imagem para conferir a conversão no simulador")
    args = p.parse_args()

    from rknn.api import RKNN

    saida = args.saida or args.onnx.with_name(f"{args.onnx.stem}-{args.alvo}.rknn")
    cortado = args.onnx.with_name(f"{args.onnx.stem}-cortado.onnx")
    cortar_cabeca(args.onnx, cortado)

    rknn = RKNN(verbose=False)
    # /255 embutido no modelo: na placa a imagem RGB uint8 entra direto.
    rknn.config(mean_values=[[0, 0, 0]], std_values=[[255, 255, 255]], target_platform=args.alvo)
    if rknn.load_onnx(model=str(cortado)) != 0 or rknn.build(do_quantization=False) != 0:
        raise SystemExit("Falha na conversão.")
    if rknn.export_rknn(str(saida)) != 0:
        raise SystemExit("Falha ao salvar o modelo.")
    cortado.unlink(missing_ok=True)
    print(f"OK: {saida}")

    if args.imagem:
        import cv2
        import numpy as np

        from app.vision.detectors import YoloOnnxDetector, decode_yolov8_heads, letterbox, parse_yolo_output

        if rknn.init_runtime() != 0:
            raise SystemExit("Simulador indisponível.")
        img = cv2.imread(str(args.imagem))
        lb, ratio, pad = letterbox(img, args.tamanho)
        heads = rknn.inference(inputs=[cv2.cvtColor(lb, cv2.COLOR_BGR2RGB)[None]], data_format="nhwc")
        out = decode_yolov8_heads([np.asarray(h, dtype=np.float32) for h in heads], args.tamanho)
        npu = parse_yolo_output(out, 0.4, 0.45, ratio, pad, img.shape[:2], "v8")
        ref = YoloOnnxDetector(str(args.onnx), args.tamanho, 0.4, 0.45).detect(img)
        print(f"NPU (simulador): {len(npu)} pessoas {[d.bbox for d in npu]}")
        print(f"ONNX original:   {len(ref)} pessoas {[d.bbox for d in ref]}")
    rknn.release()


if __name__ == "__main__":
    main()
