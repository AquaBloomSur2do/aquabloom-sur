from datetime import date, datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel

# --- Esquemas de Lake ---
# Todos los esquemas de lagos (incluido LakeUpdate) viven en `schemas_lakes.py`.


# --- Esquemas GeoJSON y Escenas por Lago ---


class GeoJSONFeature(BaseModel):
    type: Literal["Feature"] = "Feature"
    geometry: dict[str, Any] | None
    properties: dict[str, Any]


class GeoJSONFeatureCollection(BaseModel):
    type: Literal["FeatureCollection"] = "FeatureCollection"
    features: list[GeoJSONFeature]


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
