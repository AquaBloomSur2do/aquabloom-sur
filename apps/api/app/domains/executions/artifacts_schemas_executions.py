"""Esquemas del artefacto de modelo de un trabajo de entrenamiento (`public.model_artifacts`)."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field


class ModelArtifactResponse(BaseModel):
    """Metadatos del artefacto. La ruta en disco (`storage_path`) no se expone."""

    id: UUID
    job_id: UUID = Field(description="Trabajo `training` dueño del artefacto.")
    filename: str
    content_type: str
    file_size: int = Field(ge=1, description="Tamaño en bytes.")
    checksum: str = Field(
        min_length=64, max_length=64, description="SHA-256 en hexadecimal."
    )
    created_at: datetime
