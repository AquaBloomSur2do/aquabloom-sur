from datetime import date, datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field

# --- Esquemas de Lake ---
# LakeCreate, LakeSummary, LakeDetail y PaginatedLakes viven en `schemas_lakes.py`.
# LakeUpdate queda aquí hasta que PATCH /api/v1/lakes/{lake_id} migre (Tanda 2).


class LakeUpdate(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=255)
    region: str | None = Field(None, min_length=1, max_length=255)
    description: str | None = None
    geom: dict[str, Any] | None = None
    status: str | None = Field(None, min_length=1, max_length=50)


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
