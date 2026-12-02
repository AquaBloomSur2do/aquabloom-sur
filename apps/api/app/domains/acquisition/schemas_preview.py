"""Contrato HTTP de la vista satelital de un lago."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field

from apps.api.app.domains.acquisition.domain_preview import PreviewKind

PREVIEW_NOTICE = (
    "Vista Sentinel-2 L2A de Copernicus para orientarse en el lago: no es una "
    "medición ni un dato validado. El NDCI solo se calcula sobre píxeles de agua (SCL)."
)


class PreviewScene(BaseModel):
    scene_id: str
    acquired_at: datetime
    cloud_cover: float | None = Field(
        default=None, description="Nubosidad de toda la escena (%), no solo del lago."
    )


class LegendStop(BaseModel):
    value: float
    color: str


class PreviewSceneList(BaseModel):
    lake_id: UUID
    bounds: list[float] = Field(
        min_length=4,
        max_length=4,
        description="[oeste, sur, este, norte] en grados (WGS84) que cubre cada imagen.",
    )
    items: list[PreviewScene]
    kinds: list[PreviewKind]
    ndci_legend: list[LegendStop]
    notice: str
