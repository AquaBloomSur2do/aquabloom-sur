"""Esquemas Pydantic v2 para decisiones de revisión de versiones de biblioteca."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

ReviewDecision = Literal["approved", "changes_requested"]
ReviewedVersionStatus = Literal["submitted"]
ResultingVersionStatus = Literal["approved", "draft"]


class LibraryVersionReviewCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: ReviewDecision
    reason: str = Field(..., min_length=1, max_length=1000)

    @field_validator("reason", mode="before")
    @classmethod
    def normalize_reason_before_validation(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip()
        return value


class LibraryVersionReviewResponse(BaseModel):
    review_id: UUID
    version_id: UUID
    reviewer_id: UUID
    decision: ReviewDecision
    reason: str
    previous_status: ReviewedVersionStatus
    resulting_status: ResultingVersionStatus
    reviewed_at: datetime
