"""DTO de escenas satelitales (`LakeSceneCreate`, `SceneOut`, `PaginatedScenes`) según
`ENDPOINTS_API.md`."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field, field_validator

# Valor por defecto de `satellite.scenes.provider` en el esquema desplegado.
DEFAULT_SCENE_PROVIDER = "Sentinel-2"


class LakeSceneCreate(BaseModel):
    # Cuerpo de `POST /api/v1/lakes/{lake_id}/scenes`. `scene_identifier` y
    # `acquisition_date` son los del contrato; `provider` y `metadata` son opcionales y
    # toman los mismos valores por defecto que la tabla (`Sentinel-2` y `{}`).
    # Comentario y no docstring, para no publicar texto interno en el OpenAPI.

    scene_identifier: str = Field(..., min_length=1, max_length=255)
    acquisition_date: date
    provider: str = Field(DEFAULT_SCENE_PROVIDER, min_length=1, max_length=100)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("scene_identifier", "provider")
    @classmethod
    def strip_not_empty(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("El campo no puede estar vacío.")
        return cleaned


class SceneOut(BaseModel):
    id: UUID
    lake_id: UUID
    scene_identifier: str
    acquisition_date: date
    created_at: datetime


class PaginatedScenes(BaseModel):
    items: list[SceneOut]
    page: int
    page_size: int
    total: int
