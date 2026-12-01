"""Esquemas de `/api/v1/lakes` (contrato `ENDPOINTS_API.md`: LakeCreate, LakeUpdate,
LakeSummary, LakeDetail y PaginatedLakes).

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

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

LAKE_STATUSES = ("active", "inactive")
# Columnas NOT NULL de `public.lakes`: en el PATCH se pueden omitir, pero no enviar null.
NON_NULLABLE_UPDATE_FIELDS = ("name", "region", "geom", "status")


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


class LakeUpdate(BaseModel):
    # Actualización parcial: solo se aplican los campos enviados. Tipos y límites son
    # los del contrato (`LakeUpdate`); las reglas extra viven en validadores, y esto es
    # un comentario y no un docstring, para no cambiar el esquema publicado en el OpenAPI:
    # - `name` y `region` se recortan y no pueden quedar vacíos.
    # - `status` solo admite `active` o `inactive` (`is_active` se deriva de él).
    # - `name`, `region`, `geom` y `status` no aceptan `null`; `description` sí (la borra).

    name: str | None = Field(None, min_length=1, max_length=255)
    region: str | None = Field(None, min_length=1, max_length=255)
    description: str | None = None
    geom: dict[str, Any] | None = None
    status: str | None = Field(None, min_length=1, max_length=50)

    @field_validator("name", "region")
    @classmethod
    def strip_not_empty(cls, v: str | None) -> str | None:
        if v is None:
            return None
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("El campo no puede estar vacío.")
        return cleaned

    @field_validator("status")
    @classmethod
    def validate_status(cls, v: str | None) -> str | None:
        if v is not None and v not in LAKE_STATUSES:
            raise ValueError("El estado debe ser 'active' o 'inactive'.")
        return v

    @model_validator(mode="after")
    def reject_null_required_columns(self) -> LakeUpdate:
        for field_name in NON_NULLABLE_UPDATE_FIELDS:
            if field_name in self.model_fields_set and getattr(self, field_name) is None:
                raise ValueError(f"El campo {field_name} no puede ser null.")
        return self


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
