"""Endpoints de muestras in situ sobre PostgreSQL (`public.samples`).

- `GET /api/v1/samples` → `SampleListResponse`. Bearer; solo muestras de lagos a los
  que el usuario tiene acceso (filtro en SQL antes de paginar).
- `POST /api/v1/samples` → 201 `SampleResponse` (200 al repetir la misma clave de
  idempotencia con el mismo cuerpo). Roles globales `administrador`, `supervisor` o
  `investigador`, y membresía efectiva en la organización del lago de la estación.

Ámbito y fotos: ver `service_samples.py`. Si la base cae, el handler global responde
503 (nunca se expone el texto de la excepción).
"""

from __future__ import annotations

from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response, status

from apps.api.app.core.auth import get_current_principal
from apps.api.app.core.permissions import has_permission
from apps.api.app.core.responses import COMMON_ERRORS
from apps.api.app.domains.samples import service_samples
from apps.api.app.domains.samples.schemas_samples import (
    SampleCreate,
    SampleListResponse,
    SampleResponse,
)

router = APIRouter(prefix="/api/v1/samples", tags=["Samples"])

FORBIDDEN_ROLE_DETAIL = "No tienes permisos para registrar muestras."
SCOPE_FORBIDDEN_DETAIL = (
    "No tienes una membresía activa en la organización del lago de la estación."
)

_CREATE_RESPONSES: dict[int | str, dict[str, Any]] = {
    **COMMON_ERRORS,
    200: {
        "model": SampleResponse,
        "description": "Repetición con la misma clave y el mismo cuerpo.",
    },
    409: {"description": "La clave de idempotencia ya se usó con otro cuerpo."},
}


def _to_http(exc: Exception) -> HTTPException:
    if isinstance(exc, service_samples.StationNotFoundError):
        return HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="La estación no existe."
        )
    if isinstance(exc, service_samples.InactiveStationError):
        return HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="La estación o su lago no están activos.",
        )
    if isinstance(exc, service_samples.InvalidPhotoError):
        return HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=(
                "Cada foto debe ser una importación existente de tipo image/jpeg "
                "o image/png."
            ),
        )
    if isinstance(exc, service_samples.IdempotencyConflictError):
        return HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="La clave de idempotencia ya fue usada con otro cuerpo.",
        )
    return HTTPException(
        status_code=status.HTTP_403_FORBIDDEN, detail=SCOPE_FORBIDDEN_DETAIL
    )


_HANDLED = (
    service_samples.StationNotFoundError,
    service_samples.SampleScopeError,
    service_samples.InactiveStationError,
    service_samples.InvalidPhotoError,
    service_samples.IdempotencyConflictError,
)


@router.get("", response_model=SampleListResponse, responses={**COMMON_ERRORS})
def list_samples(
    quarantine: Annotated[
        bool | None,
        Query(description="Filtrar por estado de cuarentena (true/false)"),
    ] = None,
    page: Annotated[int, Query(ge=1, description="Número de página")] = 1,
    page_size: Annotated[int, Query(ge=1, le=100, description="Tamaño de página")] = 20,
    station_id: Annotated[
        UUID | None, Query(description="Filtrar por estación")
    ] = None,
    lake_id: Annotated[UUID | None, Query(description="Filtrar por lago")] = None,
    principal: dict = Depends(get_current_principal),  # noqa: B008
) -> dict[str, Any]:
    return service_samples.list_samples(
        user_id=principal["user_id"],
        is_global_admin=has_permission(principal, "admin"),
        quarantine=quarantine,
        station_id=station_id,
        lake_id=lake_id,
        page=page,
        page_size=page_size,
    )


@router.post(
    "",
    response_model=SampleResponse,
    status_code=status.HTTP_201_CREATED,
    responses=_CREATE_RESPONSES,
)
def create_sample(
    sample: SampleCreate,
    api_response: Response,
    idempotency_key: Annotated[
        str | None,
        Header(
            alias="X-Idempotency-Key",
            max_length=255,
            description=(
                "Opcional. Reintentar con la misma clave y el mismo cuerpo devuelve "
                "la muestra ya registrada (200)."
            ),
        ),
    ] = None,
    principal: dict = Depends(get_current_principal),  # noqa: B008
) -> dict[str, Any]:
    if not service_samples.can_write_samples(principal.get("role")):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail=FORBIDDEN_ROLE_DETAIL
        )
    if idempotency_key is not None:
        idempotency_key = idempotency_key.strip()
        if not idempotency_key:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="La clave de idempotencia no puede estar vacía.",
            )
    try:
        result = service_samples.create_sample(
            sample,
            user_id=principal["user_id"],
            is_global_admin=has_permission(principal, "admin"),
            idempotency_key=idempotency_key,
        )
    except _HANDLED as exc:
        raise _to_http(exc) from None
    if not result.created:
        api_response.status_code = status.HTTP_200_OK
    return result.sample
