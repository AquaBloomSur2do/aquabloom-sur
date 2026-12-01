"""DTO de escenas satelitales (`SceneOut`, `PaginatedScenes`) según `ENDPOINTS_API.md`."""

from __future__ import annotations

from datetime import date, datetime
from uuid import UUID

from pydantic import BaseModel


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
