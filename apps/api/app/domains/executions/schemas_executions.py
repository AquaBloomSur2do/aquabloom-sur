"""Esquemas Pydantic para creación y consulta de trabajos científicos."""

from __future__ import annotations

import math
from datetime import datetime
from enum import Enum
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class ScientificJobType(str, Enum):
    TRAINING = "training"
    MODELING = "modeling"
    ESTIMATION = "estimation"


class ScientificJobStatusEnum(str, Enum):
    PENDING = "pending"
    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class TrainingConfig(BaseModel):
    dataset_id: UUID
    version_id: UUID
    epochs: int = Field(default=100, gt=0)
    learning_rate: float = Field(default=0.001, gt=0)


class ModelConfig(BaseModel):
    model_name: str = Field(min_length=1)
    version: str = Field(min_length=1)
    parameters: dict[str, Any] = Field(default_factory=dict)

    @field_validator("model_name", "version")
    @classmethod
    def normalize_non_empty_text(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("El campo no puede estar vacío.")
        return normalized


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
    def normalize_required_ids(cls, value: Any) -> Any:
        if isinstance(value, UUID):
            return str(value)
        if not isinstance(value, str):
            return value
        normalized = value.strip()
        if not normalized:
            raise ValueError("El identificador no puede estar vacío.")
        return normalized

    @field_validator("model_name")
    @classmethod
    def validate_optional_model_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip()
        if not normalized:
            raise ValueError("model_name no puede estar vacío.")
        return normalized


class JobCreate(BaseModel):
    job_type: Literal["training", "modeling", "estimation"]
    config: TrainingConfig | ModelConfig | EstimationConfig

    @model_validator(mode="after")
    def validate_config_type(self) -> JobCreate:
        if self.job_type == "training" and not isinstance(self.config, TrainingConfig):
            raise ValueError(
                "La configuración debe ser TrainingConfig para trabajos 'training'."
            )
        if self.job_type == "modeling" and not isinstance(self.config, ModelConfig):
            raise ValueError(
                "La configuración debe ser ModelConfig para trabajos 'modeling'."
            )
        if self.job_type == "estimation" and not isinstance(
            self.config, EstimationConfig
        ):
            raise ValueError(
                "La configuración debe ser EstimationConfig para trabajos 'estimation'."
            )
        return self


class JobResponse(BaseModel):
    job_id: UUID
    status: str
    status_url: str
    message: str = "Trabajo científico aceptado y encolado."

    model_config = ConfigDict(from_attributes=True)


class JobStatus(BaseModel):
    job_id: UUID
    job_type: ScientificJobType
    status: ScientificJobStatusEnum
    config: dict[str, Any]
    result: dict[str, Any] | None = None
    traceability_evidence: dict[str, Any] | None = None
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
