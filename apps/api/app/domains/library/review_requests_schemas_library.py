"""Esquemas Pydantic v2 para solicitudes de revisión de versiones de biblioteca."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

ReviewRequestStatus = Literal[
    "submitted",
    "approved",
    "changes_requested",
    "withdrawn",
]


class ResourceReviewRequestCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version_id: UUID
    notes: str | None = Field(default=None, max_length=1000)

    @field_validator("notes")
    @classmethod
    def normalize_notes(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned if cleaned else None


class ResourceReviewRequestResponse(BaseModel):
    id: UUID
    version_id: UUID
    author_id: UUID
    status: ReviewRequestStatus
    notes: str | None = None
    created_at: datetime
