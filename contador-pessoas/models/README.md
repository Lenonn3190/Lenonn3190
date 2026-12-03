Modelos YOLO usados pelo detector:

- `yolov8n.onnx`: YOLOv8n 640 px, para PC (`detector: yolo`).
- `yolov8n-320.onnx`: YOLOv8n 320 px, para placas sem NPU (`detector: yolo`, `input_size: 320`).
- `yolov8n-rk3566.rknn`: YOLOv8n 640 px para a NPU da Orange Pi 3B (`detector: rknn`).

Veja as seções "Modelo YOLO" e "Orange Pi 3B" no README principal para gerá-los.
