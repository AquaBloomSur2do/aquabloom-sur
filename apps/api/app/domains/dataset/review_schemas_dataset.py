"""Esquemas de revisión, aprobación y estados de versiones de datasets (AQU-490).

Se movieron sin cambios desde `schemas_dataset.py` (que los reexporta) para que la
OpenAPI candidata no cambie: mismos nombres de clase, campos y validaciones.
"""

from datetime import datetime
from enum import Enum
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
)


class VersionState(str, Enum):
    DRAFT = "DRAFT"
    IN_REVIEW = "IN_REVIEW"
    APPROVED = "APPROVED"
    PUBLISHED = "PUBLISHED"
    ARCHIVED = "ARCHIVED"


class DatasetVersionStateUpdate(BaseModel):
    state: VersionState = Field(
        ..., description="Nuevo estado del ciclo de vida de la versión"
    )

    @field_validator("state", mode="before")
    @classmethod
    def normalize_state(cls, v: Any) -> Any:
        if isinstance(v, str):
            return v.strip().upper()
        return v


class DatasetDecisionInput(BaseModel):
    decision: Literal["accepted", "rejected"]
    reason: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=1, max_length=2000),
    ]


class DatasetVersionResponse(BaseModel):
    id: UUID
    dataset_id: UUID
    version_number: int
    status: str
    created_at: datetime
    published_at: datetime | None = None
    model_config = ConfigDict(from_attributes=True)


class IncorporateCandidatesInput(BaseModel):
    candidate_ids: list[UUID] = Field(
        ...,
        min_length=1,
        max_length=50,
        description="Lista de IDs de candidatos a incorporar desde la ingesta",
    )
