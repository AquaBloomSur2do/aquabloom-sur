"""Esquemas HTTP de estaciones de monitoreo."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator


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
    status: str | None = Field("active", min_length=1, max_length=50)


class CoordinatesUpdate(BaseModel):
    latitude: float = Field(..., ge=-90.0, le=90.0)
    longitude: float = Field(..., ge=-180.0, le=180.0)


class StationUpdate(BaseModel):
    code: str | None = Field(None, min_length=1, max_length=100)
    name: str | None = Field(None, min_length=1, max_length=255)
    description: str | None = None
    status: str | None = Field(None, min_length=1, max_length=50)
    latitude: float | None = Field(None, ge=-90.0, le=90.0)
    longitude: float | None = Field(None, ge=-180.0, le=180.0)
    coordinates: CoordinatesUpdate | None = None
    source: str | None = None
    activity: str | None = None

    @model_validator(mode="after")
    def validate_coordinate_pair(self) -> StationUpdate:
        fields_set = self.model_fields_set
        has_latitude = "latitude" in fields_set
        has_longitude = "longitude" in fields_set
        if has_latitude != has_longitude or (
            has_latitude and (self.latitude is None or self.longitude is None)
        ):
            raise ValueError("latitude y longitude deben enviarse juntas.")
        if self.coordinates is not None and (has_latitude or has_longitude):
            raise ValueError(
                "Usa coordinates o latitude/longitude, pero no ambos formatos."
            )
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
    """Anotación de apoyo para filas PostgreSQL decodificadas por psycopg."""

    data: dict[str, Any]
