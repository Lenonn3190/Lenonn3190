"""Lista as webcams encontradas: ``python -m app.check_cameras``.

Ajuda a descobrir qual número usar em ``source`` no config.yaml (0, 1, 2...).
"""

from __future__ import annotations

import os
import sys

os.environ.setdefault("OPENCV_LOG_LEVEL", "ERROR")  # esconde avisos internos ao testar índices vazios

import cv2  # noqa: E402


def probe(index: int) -> tuple[int, int] | None:
    backend = cv2.CAP_DSHOW if sys.platform == "win32" else cv2.CAP_ANY
    cap = cv2.VideoCapture(index, backend)
    try:
        if not cap.isOpened():
            return None
        ok, frame = cap.read()
        return (frame.shape[1], frame.shape[0]) if ok else None
    finally:
        cap.release()


def main(max_index: int = 5) -> None:
    print("Procurando webcams...")
    found = False
    for index in range(max_index):
        size = probe(index)
        if size:
            found = True
            print(f'  source: "{index}"  ->  funcionando ({size[0]}x{size[1]})')
    if not found:
        print("  Nenhuma webcam respondeu. Verifique o cabo, se outro programa (Teams, Zoom...) está usando a")
        print("  câmera e, no Windows, Configurações > Privacidade > Câmera > permitir apps da área de trabalho.")


if __name__ == "__main__":
    main()
