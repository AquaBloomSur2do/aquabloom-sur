"""DTOs de auditoría y moderación de biblioteca (`ENDPOINTS_API.md`)."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, StringConstraints

ReportReason = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)
]


class ResourceReportInput(BaseModel):
    """Reporte sobre una versión publicada."""

    model_config = ConfigDict(extra="forbid")

    reason: ReportReason


class ResolveReportInput(BaseModel):
    """Resolución administrativa de un reporte abierto."""

    model_config = ConfigDict(extra="forbid")

    reason: ReportReason


class AuditEventOutput(BaseModel):
    id: UUID
    organization_id: UUID
    resource_id: UUID
    version_id: UUID | None
    actor_id: UUID
    correlation_id: UUID
    action: str
    created_at: datetime


class AuditListOutput(BaseModel):
    items: list[AuditEventOutput]


class ResourceReportOutput(BaseModel):
    id: UUID
    version_id: UUID
    reported_by: UUID
    reason: str
    status: Literal["open", "resolved"]
    resolved_by: UUID | None
    resolution: str | None
    created_at: datetime
    resolved_at: datetime | None


class ResourceReportListOutput(BaseModel):
    items: list[ResourceReportOutput]
