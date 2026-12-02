"""DTOs de las referencias de evidencia de un informe piloto (`ENDPOINTS_API.md`:
`ReferenceIndex`, `EvidenceReference` y `ReportResource`)."""

from __future__ import annotations

from typing import Literal
from uuid import UUID

from pydantic import BaseModel

from apps.api.app.domains.pilot_reports.schemas_pilot_reports import (
    EvidenceReference,
    ReportResource,
)

ReferenceKind = Literal["result", "scene", "dataset", "model", "processing", "job"]


class ReferenceIndex(BaseModel):
    """Índice de referencias del informe (`GET /api/v1/reports/{id}/references`)."""

    report_id: UUID
    estimate_id: UUID
    references: dict[str, EvidenceReference]
    resources: list[ReportResource]
    missing_references: list[str]


__all__ = ["EvidenceReference", "ReferenceIndex", "ReferenceKind", "ReportResource"]
