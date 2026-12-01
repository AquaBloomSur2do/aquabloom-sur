"""`GET /api/v1/lakes/{lake_id}/estimates` (PostgreSQL).

Bearer (usuario vigente en la BD). Lago inexistente o inactivo → 404. Responde
`EstimateListOutput` omitiendo los `null` y con `Cache-Control: no-store`.
Contrato: `ENDPOINTS_API.md` (Estimaciones).
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status

from apps.api.app.core.auth import get_current_user
from apps.api.app.core.responses import COMMON_ERRORS
from apps.api.app.domains.estimates import service_estimates
from apps.api.app.domains.estimates.schemas_estimates import EstimateListOutput

router = APIRouter(prefix="/api/v1/lakes", tags=["Estimates"])

ESTIMATES_ERRORS: dict[int | str, dict[str, Any]] = {
    401: COMMON_ERRORS[401],
    404: COMMON_ERRORS[404],
}


@router.get(
    "/{lake_id}/estimates",
    response_model=EstimateListOutput,
    response_model_exclude_none=True,
    responses=ESTIMATES_ERRORS,
)
def list_lake_estimates(
    lake_id: UUID,
    response: Response,
    include_satellite: bool = Query(
        False, description="Incluir estimaciones de adquisición satelital"
    ),
    _current_user: dict = Depends(get_current_user),  # noqa: B008
) -> EstimateListOutput:
    # Estimaciones experimentales de un lago activo; sin filas → `items: []`.
    response.headers["Cache-Control"] = "no-store"
    try:
        return service_estimates.list_lake_estimates(
            lake_id, include_satellite=include_satellite
        )
    except service_estimates.EstimatesLakeNotFoundError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"El lago con id {lake_id} no existe o no está activo.",
        ) from None
