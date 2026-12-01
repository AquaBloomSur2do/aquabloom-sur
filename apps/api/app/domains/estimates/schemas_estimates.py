"""DTO de estimaciones (`EstimatePointOutput`, `EstimateListOutput`) según
`ENDPOINTS_API.md`. `EstimatePointOutput` admite campos adicionales (detalles de
predicción). La respuesta se serializa omitiendo los `null` (`exclude_none`).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

MAX_ESTIMATE_ITEMS = 2500
MAX_MEASUREMENTS = 2000


class EstimatePointOutput(BaseModel):
    model_config = ConfigDict(extra="allow")

    id: UUID
    lake_id: UUID
    point_id: str
    latitude: float | None = None
    longitude: float | None = None
    value: float
    unit: str
    variable: str
    observed_at: datetime
    status: str
    scene_id: str | None = None
    model_id: str | None = None
    model_version: str | None = None
    dataset_id: str | None = None
    dataset_version: str | None = None
    warnings: list[str]
    source: Literal["satellite_acquisition"] | None = None
    processing_version: str | None = None


class EstimateListOutput(BaseModel):
    items: list[EstimatePointOutput] = Field(max_length=MAX_ESTIMATE_ITEMS)
    measurements: list[dict[str, Any]] | None = Field(
        default=None, max_length=MAX_MEASUREMENTS
    )
    model_status: Literal["experimental"]
    scope: Literal["historical_dataset_points", "historical_and_satellite_points"]
