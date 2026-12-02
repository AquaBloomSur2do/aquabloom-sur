from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

# Borradores, validación de candidatos y manifiesto viven en `drafts_schemas_dataset`;
# revisión y estados, en `review_schemas_dataset` (AQU-490). Se reexportan aquí para
# el código que todavía los importa desde este módulo.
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
from apps.api.app.domains.dataset.review_schemas_dataset import (
    DatasetDecisionInput,
    DatasetVersionResponse,
    DatasetVersionStateUpdate,
    IncorporateCandidatesInput,
    VersionState,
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
