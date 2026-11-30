import math
from datetime import UTC, datetime
from enum import Enum
from typing import Any, Literal
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    FiniteFloat,
    field_validator,
    model_validator,
)


def normalize_processing_revision(value: Any) -> Any:
    if isinstance(value, str):
        return value.strip() or None
    return value


class TrainingConfig(BaseModel):
    dataset_id: UUID
    version_id: UUID
    epochs: int = Field(default=100, gt=0)
    learning_rate: float = Field(default=0.001, gt=0)


class ModelConfig(BaseModel):
    model_name: str
    version: str
    parameters: dict[str, Any] = {}


class InferencePoint(BaseModel):
    point_id: str = Field(min_length=1)
    latitude: float | None = Field(default=None, ge=-90, le=90, allow_inf_nan=False)
    longitude: float | None = Field(default=None, ge=-180, le=180, allow_inf_nan=False)
    features: dict[str, float] = Field(default_factory=dict)

    @field_validator("point_id")
    @classmethod
    def normalize_point_id(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("point_id no puede estar vacío.")
        return normalized

    @field_validator("features")
    @classmethod
    def validate_finite_features(cls, value: dict[str, float]) -> dict[str, float]:
        if any(not math.isfinite(feature) for feature in value.values()):
            raise ValueError("features debe contener solo valores finitos.")
        return value


class EstimationConfig(BaseModel):
    model_id: str = Field(min_length=1)
    scene_id: str = Field(min_length=1)
    points: list[InferencePoint] | None = Field(default=None, min_length=1)
    model_name: str | None = None
    model_version_id: UUID | None = None
    training_job_id: UUID | None = None
    dataset_id: UUID | None = None
    dataset_version_id: UUID | None = None

    @field_validator("model_id", "scene_id", mode="before")
    @classmethod
    def normalize_required_ids(cls, value: Any) -> str:
        if isinstance(value, UUID):
            return str(value)
        if not isinstance(value, str):
            return value
        normalized = value.strip()
        if not normalized:
            raise ValueError("El identificador no puede estar vacío.")
        return normalized


class ScientificJobType(str, Enum):
    TRAINING = "training"
    MODELING = "modeling"
    ESTIMATION = "estimation"


class ScientificJobStatusEnum(str, Enum):
    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"


class TrainingMetrics(BaseModel):
    mae: float = Field(ge=0.0)
    rmse: float = Field(ge=0.0)


class BaselineInfo(BaseModel):
    strategy: str = "mean_clorofila_a"
    target_variable: str = "clorofila_a"
    prediction_value: float
    train_sample_count: int = Field(ge=1)
    validation_sample_count: int = Field(ge=1)


class TrainingPartitionMetadata(BaseModel):
    strategy: Literal["sequential"]
    split_ratio: float = Field(gt=0, lt=1)
    train_sample_count: int = Field(ge=1)
    validation_sample_count: int = Field(ge=1)


class ReproducibilityMetadata(BaseModel):
    dataset_version_id: str
    partition: TrainingPartitionMetadata
    seed: int | None
    configuration: dict[str, Any]
    code_version: str = Field(min_length=1)
    processing_revision: str | None = None
    environment: str = Field(min_length=1)

    @field_validator("processing_revision", mode="before")
    @classmethod
    def normalize_revision(cls, value: Any) -> Any:
        return normalize_processing_revision(value)


class ProvenanceSource(BaseModel):
    id: str
    source_name: str | None = None
    checksum: str
    is_synthetic: bool = False
    is_experimental: bool = False


class DatasetProvenanceInfo(BaseModel):
    dataset_id: str = Field(min_length=1)
    version_id: str = Field(min_length=1)
    version_number: str = Field(min_length=1)
    manifest_checksum: str = Field(min_length=64, max_length=64)
    origin: Literal["synthetic", "real", "mixed", "unknown"]
    sources: list[ProvenanceSource] = Field(default_factory=list)
    pilot_fixture: dict[str, Any] | None = None


class PilotReportSource(BaseModel):
    id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    checksum: str = Field(pattern=r"^[0-9a-fA-F]{64}$")

    @field_validator("id", "name")
    @classmethod
    def normalize_source_text(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("Los campos de fuente no pueden estar vacíos.")
        return normalized

    @field_validator("checksum")
    @classmethod
    def normalize_source_checksum(cls, value: str) -> str:
        return value.lower()


class PilotManifestLink(BaseModel):
    manifest_checksum: str = Field(min_length=64, max_length=64)
    storage_path: str = "No informado"
    sources: list[PilotReportSource] | Literal["No informado"] = "No informado"

    @field_validator("storage_path", mode="before")
    @classmethod
    def normalize_storage_path(cls, value: Any) -> str:
        if not isinstance(value, str) or not value.strip():
            return "No informado"
        return value.strip()

    @field_validator("sources", mode="before")
    @classmethod
    def normalize_sources(cls, value: Any) -> Any:
        if value is None or value == []:
            return "No informado"
        if isinstance(value, list) and any(
            not isinstance(item, (dict, PilotReportSource)) for item in value
        ):
            return "No informado"
        return value

    @field_validator("manifest_checksum")
    @classmethod
    def validate_manifest_checksum(cls, value: str) -> str:
        normalized = value.strip()
        if len(normalized) != 64 or any(
            ch not in "0123456789abcdefABCDEF" for ch in normalized
        ):
            raise ValueError(
                "manifest_checksum debe ser un SHA-256 hexadecimal válido."
            )
        return normalized.lower()


class PilotReportMethod(BaseModel):
    model: str = Field(min_length=1)
    strategy: str = Field(min_length=1)
    target_variable: str = Field(min_length=1)
    split_strategy: str = Field(min_length=1)
    split_ratio: float = Field(gt=0, lt=1)
    configuration: dict[str, Any] = Field(default_factory=dict)
    code_version: str = Field(min_length=1)
    environment: str = Field(min_length=1)


class PilotReportResults(BaseModel):
    prediction_value: FiniteFloat
    unit: str = Field(default="ug/L", min_length=1)
    predictions: list[FiniteFloat] = Field(min_length=1)
    metrics: TrainingMetrics
    train_sample_count: int = Field(ge=1)
    validation_sample_count: int = Field(ge=1)

    @field_validator("unit", mode="before")
    @classmethod
    def normalize_unit(cls, value: Any) -> Any:
        if isinstance(value, str):
            stripped = value.strip()
            return stripped if stripped else "ug/L"
        return value


class PilotReportProvenance(BaseModel):
    dataset_id: str = "No informado"
    dataset_version_id: str = Field(min_length=1)
    scene_id: str = "No informado"
    scene_identifier: str = "No informado"
    model_version_id: str = "No informado"
    execution_job_id: str = "No informado"
    processing_revision: str | None = None
    manifest: PilotManifestLink

    @field_validator(
        "dataset_id",
        "scene_id",
        "model_version_id",
        "execution_job_id",
        mode="before",
    )
    @classmethod
    def validate_reference_uuid_or_missing(cls, value: Any) -> str:
        if value is None:
            return "No informado"
        if isinstance(value, UUID):
            return str(value)
        if not isinstance(value, str):
            raise TypeError("La referencia debe ser un UUID o 'No informado'.")
        normalized = value.strip()
        if normalized == "No informado":
            return normalized
        try:
            return str(UUID(normalized))
        except ValueError as exc:
            raise ValueError(
                "La referencia debe ser un UUID válido o 'No informado'."
            ) from exc

    @field_validator("dataset_version_id")
    @classmethod
    def validate_dataset_version_uuid(cls, value: str) -> str:
        try:
            return str(UUID(value.strip()))
        except ValueError as exc:
            raise ValueError("dataset_version_id requiere un UUID válido.") from exc

    @field_validator("scene_identifier", mode="before")
    @classmethod
    def normalize_scene_identifier(cls, value: Any) -> str:
        if not isinstance(value, str):
            return "No informado"
        normalized = value.strip()
        return normalized or "No informado"

    @field_validator("processing_revision", mode="before")
    @classmethod
    def normalize_revision(cls, value: Any) -> Any:
        return normalize_processing_revision(value)


class PilotReport(BaseModel):
    job_type: Literal["training", "estimation"] = "training"
    status: Literal["completed", "failed"] = "completed"
    generated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    method: PilotReportMethod
    results: PilotReportResults
    limitations: list[str] = Field(min_length=1)
    provenance: PilotReportProvenance

    @field_validator("limitations")
    @classmethod
    def validate_non_empty_limitations(cls, value: list[str]) -> list[str]:
        cleaned = [
            item.strip() for item in value if isinstance(item, str) and item.strip()
        ]
        if not cleaned:
            raise ValueError(
                "limitations debe contener al menos una limitación explícita."
            )
        return cleaned

    @field_validator("generated_at")
    @classmethod
    def normalize_generated_at_utc(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("generated_at debe incluir zona horaria UTC.")
        return value.astimezone(UTC)


class TrainingResult(BaseModel):
    model: str = "baseline"
    baseline: BaselineInfo
    prediction_value: float
    predictions: list[float]
    metrics: TrainingMetrics
    version: str | None = None
    dataset_version_id: str | None = None
    model_version_id: str | None = None
    reproducibility: ReproducibilityMetadata | None = None
    pilot_report: PilotReport | None = None
    status: ScientificJobStatusEnum = ScientificJobStatusEnum.COMPLETED
    warnings: list[str] = Field(default_factory=list)
    provenance: DatasetProvenanceInfo | None = None
    limitations: list[str] = Field(default_factory=list)


class TraceabilityEvidence(BaseModel):
    job_id: UUID
    scene_id: UUID
    dataset_version_id: UUID
    model_id: str = Field(min_length=1)
    processing_id: UUID


class JobCreate(BaseModel):
    job_type: Literal["training", "modeling", "estimation"]
    config: TrainingConfig | ModelConfig | EstimationConfig

    @model_validator(mode="after")
    def validate_config_type(self) -> "JobCreate":
        if self.job_type == "training" and not isinstance(self.config, TrainingConfig):
            raise ValueError(
                "La configuración debe ser TrainingConfig para trabajos 'training'"
            )
        if self.job_type == "modeling" and not isinstance(self.config, ModelConfig):
            raise ValueError(
                "La configuración debe ser ModelConfig para trabajos 'modeling'"
            )
        if self.job_type == "estimation" and not isinstance(
            self.config, EstimationConfig
        ):
            raise ValueError(
                "La configuración debe ser EstimationConfig para trabajos 'estimation'"
            )
        return self


class JobResponse(BaseModel):
    job_id: UUID
    status: str
    status_url: str
    message: str = "Job accepted and processing in background"

    model_config = ConfigDict(from_attributes=True)


class JobStatus(BaseModel):
    id: UUID = Field(alias="job_id")
    job_type: ScientificJobType
    status: ScientificJobStatusEnum
    config: dict[str, Any]
    result: TrainingResult | dict[str, Any] | None = None
    traceability_evidence: TraceabilityEvidence | None = None
    dataset_version_id: UUID | None = None
    model_version_id: UUID | None = None
    scene_id: UUID | None = None
    requested_by: UUID | None = None
    error_message: str | None = None
    created_at: datetime
    started_at: datetime | None = None
    completed_at: datetime | None = None
    updated_at: datetime | None = None

    model_config = ConfigDict(from_attributes=True, populate_by_name=True)


class ModelScopeSpec(BaseModel):
    model_version_id: UUID
    lake_id: UUID
    target_variable: str = "chlorophyll_a"
    unit: str = "ug/L"
    required_index: str = "NDCI"
    min_index_value: float = -1.0
    max_index_value: float = 1.0
    status: str = "ACTIVE"

    model_config = ConfigDict(from_attributes=True)


class SpectralObservationInput(BaseModel):
    observation_id: UUID
    lake_id: UUID
    scene_id: UUID
    spectral_index: str
    index_value: float
    quality: str = "VALID"

    model_config = ConfigDict(from_attributes=True)


class EstimationRequestInput(BaseModel):
    lake_id: UUID
    scene_id: UUID
    target_variable: str = "chlorophyll_a"
    unit: str = "ug/L"
    required_index: str = "NDCI"
    observations: list[SpectralObservationInput] = Field(min_length=1)


class ValidatedEstimationInput(BaseModel):
    model_version_id: UUID
    lake_id: UUID
    scene_id: UUID
    target_variable: str
    unit: str
    required_index: str
    valid_observation_count: int
    warnings: list[str] = Field(default_factory=list)


class PilotMetricsResult(BaseModel):
    sample_count: int = Field(ge=1)
    mae: float = Field(ge=0.0)
    rmse: float = Field(ge=0.0)
    bias: float
    r2_computable: bool
    r2: float | None = None
    limitations: list[str] = Field(default_factory=list)


class ModelArtifactAccess(BaseModel):
    job_id: UUID
    download_url: str
    expires_in: int = Field(gt=0)
    checksum: str | None = None
    size_bytes: int | None = Field(default=None, ge=0)


class PilotReportSaveRequest(BaseModel):
    title: str | None = Field(default=None, max_length=200)
    report: PilotReport | None = None

    @field_validator("title")
    @classmethod
    def normalize_title(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip()
        if not normalized:
            raise ValueError("title no puede estar vacío.")
        return normalized


class SavedPilotReport(BaseModel):
    id: UUID = Field(alias="report_id")
    job_id: UUID
    organization_id: UUID
    dataset_version_id: UUID | None = None
    model_version_id: UUID | None = None
    title: str | None = None
    report: PilotReport
    created_by: UUID | None = None
    created_at: datetime
    updated_at: datetime | None = None

    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    @model_validator(mode="after")
    def validate_execution_link(self) -> "SavedPilotReport":
        if self.report.provenance.execution_job_id != str(self.job_id):
            raise ValueError("execution_job_id del informe debe coincidir con job_id.")
        return self


class PilotReportListResponse(BaseModel):
    items: list[SavedPilotReport] = Field(default_factory=list)
    total: int = Field(ge=0)
