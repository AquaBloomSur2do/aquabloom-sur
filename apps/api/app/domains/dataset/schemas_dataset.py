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

# Borradores, validación de candidatos y manifiesto viven en `drafts_schemas_dataset`.
# Se reexportan aquí para el código que todavía los importa desde este módulo.
from apps.api.app.domains.dataset.drafts_schemas_dataset import (
    CandidateState,
    CandidateValidationPayload,
    CandidateVariableMetadata,
    DatasetCandidateBase,
    DatasetCandidateResponse,
    DatasetDecisionCreate,
    DatasetManifest,
    DatasetManifestBase,
    DatasetManifestResponse,
    DatasetVersionBase,
    ManifestItem,
    ManifestRule,
    PilotFixtureInput,
    PilotFixtureMetadata,
)

__all__ = [
    "CandidateState",
    "CandidateValidationPayload",
    "CandidateVariableMetadata",
    "DatasetCandidateBase",
    "DatasetCandidateResponse",
    "DatasetDecisionCreate",
    "DatasetDecisionInput",
    "DatasetManifest",
    "DatasetManifestBase",
    "DatasetManifestResponse",
    "DatasetProvenance",
    "DatasetVersionBase",
    "DatasetVersionResponse",
    "DatasetVersionStateUpdate",
    "IncorporateCandidatesInput",
    "ManifestItem",
    "ManifestRule",
    "PilotFixtureInput",
    "PilotFixtureMetadata",
    "TrainingManifestResponse",
    "VersionState",
]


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


class TrainingManifestResponse(BaseModel):
    version_id: UUID
    manifest_id: UUID
    variables: list[str] = Field(..., max_length=50)
    checksum: str
    download_url: str

    model_config = ConfigDict(from_attributes=True)


class DatasetProvenance(BaseModel):
    dataset_id: str
    version_id: str
    version_number: str
    manifest_checksum: str
    origin: Literal["synthetic", "real", "mixed", "unknown"]
    sources: list[ManifestItem]
    pilot_fixture: PilotFixtureMetadata | None = None
