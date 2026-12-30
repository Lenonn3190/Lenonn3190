"""Configuração da aplicação.

A configuração vive em um arquivo YAML (padrão: ``config/config.yaml``) e pode
ser parcialmente sobrescrita por variáveis de ambiente. Alterações feitas pelo
painel (nome do evento, salas e cercas) são gravadas de volta no mesmo arquivo
de forma atômica, então sobrevivem a reinícios.

Coordenadas das cercas são **normalizadas** (0..1) em relação ao quadro, o que
as torna independentes da resolução da câmera.
"""

from __future__ import annotations

import os
import re
import tempfile
import threading
import unicodedata
import uuid
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field, field_validator, model_validator

DEFAULT_CONFIG_PATH = Path("config/config.yaml")
EXAMPLE_CONFIG_PATH = Path("config/config.example.yaml")

Point = tuple[float, float]


def new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


def slugify(text: str) -> str:
    # "Auditório Ç" -> "auditorio-c" (remove acentos antes de filtrar)
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_text.lower()).strip("-")
    return slug or new_id("id")


class RoomConfig(BaseModel):
    id: str
    name: str = Field(min_length=1, max_length=80)
    capacity: int | None = Field(default=None, ge=1, description="Lotação máxima (opcional)")


class FenceConfig(BaseModel):
    """Cerca virtual: um segmento de reta desenhado sobre a imagem de uma câmera.

    ``inside_side`` indica de que lado do vetor p1→p2 fica o *interior* da sala
    (``left``/``right``, olhando de p1 para p2 na imagem). Atravessar a cerca em
    direção a esse lado conta como ENTRADA; no sentido oposto, SAÍDA.

    ``outside_room_id`` é opcional: use quando a cerca divide duas salas
    monitoradas. Entrar em ``room_id`` passa a significar sair de
    ``outside_room_id`` (e vice-versa).
    """

    id: str
    name: str = Field(min_length=1, max_length=80)
    camera_id: str
    room_id: str
    outside_room_id: str | None = None
    p1: Point
    p2: Point
    inside_side: Literal["left", "right"] = "left"
    enabled: bool = True

    @field_validator("p1", "p2")
    @classmethod
    def _normalized(cls, value: Point) -> Point:
        x, y = value
        if not (0.0 <= x <= 1.0 and 0.0 <= y <= 1.0):
            raise ValueError("coordenadas devem estar normalizadas entre 0 e 1")
        return (float(x), float(y))

    @model_validator(mode="after")
    def _check(self) -> FenceConfig:
        if self.p1 == self.p2:
            raise ValueError("p1 e p2 não podem ser o mesmo ponto")
        if self.outside_room_id == self.room_id:
            raise ValueError("outside_room_id deve ser diferente de room_id")
        return self


class CameraConfig(BaseModel):
    id: str
    name: str
    # "0", "1"... = webcam; "rtsp://..." / "http://..." = stream; caminho = arquivo;
    # "synthetic" = cena simulada para demonstração/testes.
    source: str = "synthetic"
    enabled: bool = True
    detector: Literal["yolo", "rknn", "mog2", "hog"] = "mog2"
    # Ponto do objeto usado para cruzar a cerca: centro da caixa (câmera de teto)
    # ou base da caixa/pés (câmera em ângulo).
    anchor: Literal["center", "bottom"] = "center"
    frame_width: int = Field(default=960, ge=160, le=3840)
    max_fps: float = Field(default=15.0, gt=0, le=60)  # análises (detecção) por segundo
    # Imagens por segundo no painel (webcam/stream); não depende da velocidade da detecção.
    stream_fps: float = Field(default=25.0, gt=0, le=60)
    loop_file: bool = True


class YoloConfig(BaseModel):
    model_path: str = "models/yolov8n.onnx"
    layout: Literal["v8", "v5"] = "v8"  # v8 também vale para YOLO11
    input_size: int = 640
    confidence: float = Field(default=0.40, ge=0.05, le=0.99)
    nms_threshold: float = Field(default=0.45, ge=0.05, le=0.95)


class Mog2Config(BaseModel):
    history: int = 300
    var_threshold: float = 32.0
    # Área mínima/máxima do blob em fração da área do quadro.
    min_area_ratio: float = 0.0015
    max_area_ratio: float = 0.25


class TrackerConfig(BaseModel):
    # Distância máxima (fração da diagonal do quadro) para associar detecções.
    max_distance_ratio: float = Field(default=0.12, gt=0, le=1)
    max_disappeared: int = Field(default=12, ge=1)
    min_hits: int = Field(default=3, ge=1, description="Quadros até a trilha ser confirmada")
    # Tempo mínimo que uma pessoa encoberta continua com o mesmo número.
    max_lost_seconds: float = Field(default=1.5, ge=0, le=10)
    # Detecções fracas (entre este valor e yolo.confidence) só servem para manter
    # quem já está sendo seguido; nunca criam uma pessoa nova.
    low_confidence: float = Field(default=0.2, ge=0.05, le=0.99)


class CountingConfig(BaseModel):
    # Zona morta em torno da cerca (fração da diagonal): evita contagens duplas
    # quando a pessoa para em cima da linha e a detecção "treme".
    hysteresis_ratio: float = Field(default=0.015, ge=0, le=0.2)
    # "Tamanho da bolinha" nas pontas da cerca (fração da diagonal): quem passa raspando conta.
    end_tolerance_ratio: float = Field(default=0.02, ge=0, le=0.2)
    clamp_occupancy_at_zero: bool = True


class ServerConfig(BaseModel):
    host: str = "0.0.0.0"
    port: int = 8000
    database_path: str = "data/contador.db"
    jpeg_quality: int = Field(default=75, ge=30, le=95)


class AppConfig(BaseModel):
    event_name: str = Field(default="Meu Evento", min_length=1, max_length=120)
    rooms: list[RoomConfig] = Field(default_factory=list)
    cameras: list[CameraConfig] = Field(default_factory=list)
    fences: list[FenceConfig] = Field(default_factory=list)
    yolo: YoloConfig = Field(default_factory=YoloConfig)
    mog2: Mog2Config = Field(default_factory=Mog2Config)
    tracker: TrackerConfig = Field(default_factory=TrackerConfig)
    counting: CountingConfig = Field(default_factory=CountingConfig)
    server: ServerConfig = Field(default_factory=ServerConfig)

    @model_validator(mode="after")
    def _references(self) -> AppConfig:
        room_ids = [r.id for r in self.rooms]
        camera_ids = [c.id for c in self.cameras]
        fence_ids = [f.id for f in self.fences]
        for label, ids in (("sala", room_ids), ("câmera", camera_ids), ("cerca", fence_ids)):
            if len(ids) != len(set(ids)):
                raise ValueError(f"há ids de {label} duplicados")
        for fence in self.fences:
            if fence.camera_id not in camera_ids:
                raise ValueError(f"cerca '{fence.id}' aponta para câmera inexistente")
            for rid in (fence.room_id, fence.outside_room_id):
                if rid is not None and rid not in room_ids:
                    raise ValueError(f"cerca '{fence.id}' aponta para sala inexistente '{rid}'")
        return self

    def room(self, room_id: str) -> RoomConfig | None:
        return next((r for r in self.rooms if r.id == room_id), None)

    def fences_for_camera(self, camera_id: str) -> list[FenceConfig]:
        return [f for f in self.fences if f.camera_id == camera_id and f.enabled]


def _apply_env_overrides(data: dict) -> dict:
    """Variáveis de ambiente têm prioridade sobre o arquivo (úteis em Docker)."""
    if name := os.getenv("EVENT_NAME"):
        data["event_name"] = name
    server = data.setdefault("server", {})
    if db := os.getenv("DB_PATH"):
        server["database_path"] = db
    if host := os.getenv("HOST"):
        server["host"] = host
    if port := os.getenv("PORT"):
        server["port"] = int(port)
    # Atalho: troca a fonte da primeira câmera sem editar o YAML.
    if (source := os.getenv("CAMERA_SOURCE")) and data.get("cameras"):
        data["cameras"][0]["source"] = source
    return data


class ConfigStore:
    """Mantém a configuração em memória e persiste alterações com segurança.

    Cada alteração incrementa ``version``; os workers de câmera comparam esse
    número para recarregar as cercas sem precisar reiniciar o processo.
    """

    def __init__(self, path: Path, config: AppConfig) -> None:
        self._path = path
        self._config = config
        self._lock = threading.RLock()
        self._version = 0

    @classmethod
    def load(cls, path: Path | None = None) -> ConfigStore:
        path = Path(path or os.getenv("CONFIG_PATH") or DEFAULT_CONFIG_PATH)
        if path.exists():
            raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        elif EXAMPLE_CONFIG_PATH.exists():
            raw = yaml.safe_load(EXAMPLE_CONFIG_PATH.read_text(encoding="utf-8")) or {}
        else:
            raw = {}
        config = AppConfig.model_validate(_apply_env_overrides(raw))
        store = cls(path, config)
        if not path.exists():
            store._persist()
        return store

    @property
    def config(self) -> AppConfig:
        with self._lock:
            return self._config

    @property
    def version(self) -> int:
        return self._version

    def update(self, mutator) -> AppConfig:
        """Aplica ``mutator(dict)`` sobre uma cópia, valida e só então grava.

        Se a validação falhar, nada muda (nem em memória nem em disco).
        """
        with self._lock:
            data = self._config.model_dump(mode="python")
            mutator(data)
            new_config = AppConfig.model_validate(data)
            self._config = new_config
            self._version += 1
            self._persist()
            return new_config

    def _persist(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        payload = self._config.model_dump(mode="json")
        fd, tmp = tempfile.mkstemp(dir=self._path.parent, suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                yaml.safe_dump(payload, fh, allow_unicode=True, sort_keys=False)
            os.replace(tmp, self._path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
