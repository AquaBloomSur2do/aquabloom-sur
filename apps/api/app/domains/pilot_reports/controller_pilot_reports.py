"""Informes piloto sobre PostgreSQL (`ENDPOINTS_API.md`, Informes).

- `POST /api/v1/reports`: 201 `PilotReportOutput`; 403, 404, 409, 422, 429.
- `GET /api/v1/reports?limit=&offset=`: informes visibles (los privados, solo su dueño).
- `GET /api/v1/reports/{report_id}`: 404 si no existe o no es visible.
"""

from __future__ import annotations

from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.concurrency import run_in_threadpool

from apps.api.app.core.auth import get_current_principal
from apps.api.app.domains.pilot_reports import service_pilot_reports as service
from apps.api.app.domains.pilot_reports.schemas_pilot_reports import (
    PilotReportInput,
    PilotReportListOutput,
    PilotReportOutput,
)

router = APIRouter(prefix="/api/v1/reports", tags=["Pilot Reports"])


def _http_error(exc: Exception) -> HTTPException:
    if isinstance(exc, service.ReportForbiddenError):
        return HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc))
    if isinstance(exc, service.ReportNotFoundError):
        return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
    return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))


_DOMAIN_ERRORS = (
    service.ReportForbiddenError,
    service.ReportNotFoundError,
    service.ReportConflictError,
)


@router.post(
    "",
    response_model=PilotReportOutput,
    status_code=status.HTTP_201_CREATED,
    responses={
        403: {"description": "Sin permiso de autor o cita incompatible."},
        404: {"description": "Estimación o recurso inexistente."},
        409: {
            "description": (
                "Límite de informes, versión sin publicar o versión de dataset distinta."
            )
        },
        429: {"description": "Límite de escrituras; incluye Retry-After."},
    },
)
async def create_pilot_report(
    payload: PilotReportInput,
    principal: Annotated[dict[str, Any], Depends(get_current_principal)],
) -> Any:
    try:
        return await run_in_threadpool(
            service.create_report, payload, principal=principal
        )
    except _DOMAIN_ERRORS as exc:
        raise _http_error(exc) from None


@router.get("", response_model=PilotReportListOutput)
async def list_pilot_reports(
    principal: Annotated[dict[str, Any], Depends(get_current_principal)],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0, le=50000)] = 0,
) -> Any:
    return await run_in_threadpool(
        service.list_reports, principal=principal, limit=limit, offset=offset
    )


@router.get(
    "/{report_id}",
    response_model=PilotReportOutput,
    responses={404: {"description": "Informe ausente o invisible."}},
)
async def get_pilot_report(
    report_id: UUID,
    principal: Annotated[dict[str, Any], Depends(get_current_principal)],
) -> Any:
    try:
        return await run_in_threadpool(
            service.get_report, report_id, principal=principal
        )
    except _DOMAIN_ERRORS as exc:
        raise _http_error(exc) from None
