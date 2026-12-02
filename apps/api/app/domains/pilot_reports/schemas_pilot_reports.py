"""DTOs de informes piloto (`ENDPOINTS_API.md`: `PilotReportInput`, `PilotReportOutput`,
`PilotReportPayload`, `EvidenceReference`, `ReportResource`, `ReferenceMetrics` y el
listado de informes)."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

MAX_CITED_VERSIONS = 10

ReportVisibility = Literal["private", "organization"]
Title = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)
]
LongText = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=8000)
]
DatasetVersion = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)
]


class PilotReportInput(BaseModel):
    """Alta de un informe piloto a partir de una estimación y versiones publicadas."""

    model_config = ConfigDict(extra="forbid")

    organization_id: UUID
    estimate_id: UUID
    visibility: ReportVisibility = "private"
    title: Title
    method: LongText
    limitations: LongText
    resource_version_ids: list[UUID] = Field(
        default_factory=list, max_length=MAX_CITED_VERSIONS
    )
    expected_dataset_version: DatasetVersion | None = None

    @field_validator("resource_version_ids")
    @classmethod
    def reject_duplicate_citations(cls, value: list[UUID]) -> list[UUID]:
        if len(set(value)) != len(value):
            raise ValueError("resource_version_ids no puede repetir versiones.")
        return value


class EvidenceReference(BaseModel):
    """Referencia de evidencia; según su tipo agrega campos (`value`, `version`, ...)."""

    model_config = ConfigDict(extra="allow")

    id: str | None
    available: bool
    href: str | None


class ReportResource(BaseModel):
    """Versión publicada de biblioteca citada por el informe."""

    id: UUID
    resource_id: UUID
    version: int
    license: str
    source_url: str
    attribution: str
    checksum: str | None
    href: str


class ReferenceMetrics(BaseModel):
    sample_count: int = Field(ge=2)
    mae: float = Field(ge=0)
    rmse: float = Field(ge=0)
    r2: float | None
    unit: Literal["µg/L"]


class PilotReportPayload(BaseModel):
    schema_: Literal["aquabloom-pilot-report-v1"] = Field(alias="schema")
    title: str
    method: str
    limitations: str
    content_format: Literal["plain_text"]
    experimental: Literal[True]
    warnings: list[str]
    references: dict[str, EvidenceReference]
    resources: list[ReportResource]
    quality: dict | None
    measurement: dict | None
    metrics: ReferenceMetrics | None
    metrics_scope: str
    missing_references: list[str]

    model_config = ConfigDict(populate_by_name=True, serialize_by_alias=True)


class PilotReportOutput(BaseModel):
    id: UUID
    organization_id: UUID
    owner_id: UUID
    visibility: ReportVisibility
    title: str
    method: str
    limitations: str
    estimate_id: UUID
    payload: PilotReportPayload
    created_at: datetime


class PilotReportListItem(BaseModel):
    id: UUID
    organization_id: UUID
    owner_id: UUID
    estimate_id: UUID
    visibility: ReportVisibility
    title: str
    created_at: datetime


class PilotReportListOutput(BaseModel):
    items: list[PilotReportListItem]
    limit: int
    offset: int
