"""Esquemas HTTP de estaciones de monitoreo."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

StationStatus = Literal["active", "inactive"]


def _clean_text(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        raise ValueError("El campo no puede estar vacío ni contener solo espacios.")
    return cleaned


class GeoJsonPoint(BaseModel):
    type: Literal["Point"] = "Point"
    coordinates: list[float] | tuple[float, float] = Field(
        ..., description="Coordenadas en formato [longitud, latitud]"
    )


GeoJSONPoint = GeoJsonPoint


class StationCreate(BaseModel):
    code: str = Field(..., min_length=1, max_length=100)
    name: str = Field(..., min_length=1, max_length=255)
    latitude: float = Field(..., ge=-90.0, le=90.0)
    longitude: float = Field(..., ge=-180.0, le=180.0)
    description: str | None = None
    status: StationStatus | None = "active"

    @field_validator("code", "name")
    @classmethod
    def trim_required(cls, value: str) -> str:
        cleaned = _clean_text(value)
        assert cleaned is not None
        return cleaned

    @field_validator("status")
    @classmethod
    def require_non_null_status(cls, value: str | None) -> str:
        if value is None:
            raise ValueError("status debe ser 'active' o 'inactive'.")
        return value


class CoordinatesUpdate(BaseModel):
    latitude: float = Field(..., ge=-90.0, le=90.0)
    longitude: float = Field(..., ge=-180.0, le=180.0)


class StationUpdate(BaseModel):
    code: str | None = Field(None, min_length=1, max_length=100)
    name: str | None = Field(None, min_length=1, max_length=255)
    description: str | None = None
    status: StationStatus | None = None
    latitude: float | None = Field(None, ge=-90.0, le=90.0)
    longitude: float | None = Field(None, ge=-180.0, le=180.0)
    coordinates: CoordinatesUpdate | None = None
    source: str | None = None
    activity: str | None = None

    @field_validator("code", "name")
    @classmethod
    def trim_optional(cls, value: str | None) -> str | None:
        return _clean_text(value)

    @model_validator(mode="after")
    def validate_fields(self) -> StationUpdate:
        fields_set = self.model_fields_set
        for key in ("code", "name", "status"):
            if key in fields_set and getattr(self, key) is None:
                raise ValueError(f"{key} no puede ser nulo.")
        has_lat, has_lon = "latitude" in fields_set, "longitude" in fields_set
        if has_lat != has_lon or (has_lat and (self.latitude is None or self.longitude is None)):
            raise ValueError("latitude y longitude deben enviarse juntas.")
        if self.coordinates is not None and (has_lat or has_lon):
            raise ValueError("Usa coordinates o latitude/longitude, pero no ambos formatos.")
        return self


class StationOut(BaseModel):
    id: UUID
    lake_id: UUID
    code: str
    name: str
    point: GeoJSONPoint
    description: str | None = None
    status: str
    created_at: datetime
    updated_at: datetime
    model_config = ConfigDict(from_attributes=True)


class StationCreated(BaseModel):
    id: UUID
    message: Literal["Estación creada exitosamente."]


class StationErrorDetail(BaseModel):
    message: str


class StationRow(BaseModel):
    data: dict[str, Any]
