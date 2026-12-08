"""Contratos de entrada da API (validação com Pydantic)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator

Point = tuple[float, float]


class SettingsIn(BaseModel):
    event_name: str = Field(min_length=1, max_length=120)

    @field_validator("event_name")
    @classmethod
    def _strip(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("nome do evento não pode ser vazio")
        return value


class RoomIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    capacity: int | None = Field(default=None, ge=1)


class FenceIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    camera_id: str
    room_id: str
    outside_room_id: str | None = None
    p1: Point
    p2: Point
    inside_side: Literal["left", "right"] = "left"
    enabled: bool = True


class AdjustIn(BaseModel):
    delta: int = Field(ge=-100, le=100)

    @field_validator("delta")
    @classmethod
    def _non_zero(cls, value: int) -> int:
        if value == 0:
            raise ValueError("delta deve ser diferente de zero")
        return value


class ResetIn(BaseModel):
    event_name: str | None = Field(default=None, max_length=120)


class CameraSourceIn(BaseModel):
    # "0", "1"... = webcam; "synthetic" = cena simulada.
    source: str = Field(pattern=r"^(\d{1,2}|synthetic)$")


class SimulateIn(BaseModel):
    hours: float = Field(default=4, ge=0.5, le=12)
