"""Esquemas de `/api/v1/lakes` (contrato `ENDPOINTS_API.md`: LakeCreate, LakeSummary,
LakeDetail y PaginatedLakes).

`stations_count` no está en el contrato, pero la web lo usa en el listado
(`apps/web/src/pages/LakesList.tsx`): se mantiene como campo adicional, compatible con
clientes que lo ignoran.

La geometría se valida en `service_lakes.validate_lake_polygon` (tipo, números finitos,
rangos y anillo cerrado) para responder 422 con un mensaje de negocio.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


class LakeBase(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    region: str = Field(..., min_length=1, max_length=255)
    description: str | None = Field(None)

    @field_validator("name", "region")
    @classmethod
    def validate_not_empty(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("El campo no puede estar vacío.")
        return v


class LakeCreate(LakeBase):
    geom: dict[str, Any] = Field(..., description="Geometría GeoJSON Polygon")


class LakeSummary(LakeBase):
    id: UUID
    status: str
    stations_count: int = 0

    model_config = ConfigDict(from_attributes=True)


class LakeDetail(LakeSummary):
    geom: dict[str, Any]
    created_at: datetime
    updated_at: datetime


class PaginatedLakes(BaseModel):
    items: list[LakeSummary]
    page: int
    page_size: int
    total: int
