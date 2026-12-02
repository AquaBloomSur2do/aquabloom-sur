"""Schemas del CSV y manifiesto de entrenamiento de datasets (AQU-491)."""

from __future__ import annotations

from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class TrainingManifestResponse(BaseModel):
    version_id: UUID
    manifest_id: UUID
    variables: list[str] = Field(..., max_length=50)
    checksum: str
    download_url: str
    manifest_version: str = "1.0.0"
    sources: list[str] = Field(default_factory=list)
    is_experimental: bool = False
    is_synthetic: bool = False

    model_config = ConfigDict(from_attributes=True)
