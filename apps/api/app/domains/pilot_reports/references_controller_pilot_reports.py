"""Referencias de evidencia de informes piloto (`ENDPOINTS_API.md`, Informes).

- `GET /api/v1/reports/{report_id}/references`: `ReferenceIndex` como adjunto
  `referencias-{report_id}.json` con `Cache-Control: no-store`; 404 si el informe no
  existe o no es visible.
- `GET /api/v1/reports/{report_id}/references/{kind}`: `EvidenceReference`; `kind`
  fuera de `result|scene|dataset|model|processing|job` es 422; informe invisible o
  referencia no disponible es 404.
"""

from __future__ import annotations

from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response, status
from fastapi.concurrency import run_in_threadpool

from apps.api.app.core.auth import get_current_principal
from apps.api.app.domains.pilot_reports import (
    references_service_pilot_reports as service,
)
from apps.api.app.domains.pilot_reports.references_schemas_pilot_reports import (
    EvidenceReference,
    ReferenceIndex,
    ReferenceKind,
)
from apps.api.app.domains.pilot_reports.service_pilot_reports import (
    ReportNotFoundError,
)

router = APIRouter(prefix="/api/v1/reports", tags=["Pilot Reports"])


@router.get(
    "/{report_id}/references",
    response_model=ReferenceIndex,
    responses={
        200: {
            "description": (
                'JSON adjunto `referencias-{report_id}.json` con "Cache-Control: '
                'no-store".'
            )
        },
        404: {"description": "Informe ausente o invisible."},
    },
)
async def get_report_references(
    report_id: UUID,
    response: Response,
    principal: Annotated[dict[str, Any], Depends(get_current_principal)],
) -> Any:
    try:
        index = await run_in_threadpool(
            service.get_reference_index, report_id, principal=principal
        )
    except ReportNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from None
    response.headers["Content-Disposition"] = (
        f'attachment; filename="referencias-{report_id}.json"'
    )
    response.headers["Cache-Control"] = "no-store"
    return index


@router.get(
    "/{report_id}/references/{kind}",
    response_model=EvidenceReference,
    responses={
        404: {"description": "Informe invisible o ausente, o referencia no disponible."}
    },
)
async def get_report_reference(
    report_id: UUID,
    kind: ReferenceKind,
    principal: Annotated[dict[str, Any], Depends(get_current_principal)],
) -> Any:
    try:
        return await run_in_threadpool(
            service.get_reference, report_id, kind, principal=principal
        )
    except ReportNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from None
