"""Endpoints de `/api/v1/observations` sobre PostgreSQL (ya no pasan por el proxy).

- `POST /api/v1/observations` → 201 `SpectralObservationResponse`.
- `GET /api/v1/observations?scene_id&sample_id` → arreglo (`[]` sin filas).

Acceso: Bearer con sesión vigente y membresía activa en la organización del lago de
la escena (se obtiene del lago; `X-Organization-ID` es opcional y, si llega, debe
coincidir). Lago sin organización: solo el administrador global. Contrato:
`ENDPOINTS_API.md` (Observaciones espectrales).
"""

from __future__ import annotations

from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, status

from apps.api.app.core.auth import get_current_principal
from apps.api.app.core.permissions import has_permission
from apps.api.app.core.responses import COMMON_ERRORS
from apps.api.app.domains.observations import service_observations
from apps.api.app.domains.observations.schemas_observations import (
    SpectralObservationCreate,
    SpectralObservationResponse,
)

router = APIRouter(prefix="/api/v1/observations", tags=["Observations"])

# Opcional: el contrato no lo exige. Si llega, debe ser la organización del lago.
OrganizationHeader = Annotated[
    UUID | None,
    Header(
        alias="X-Organization-ID",
        description="Opcional. Si se envía, debe ser la organización del lago.",
    ),
]


def _access(principal: dict[str, Any], organization_id: UUID | None) -> dict[str, Any]:
    return {
        "user_id": principal["user_id"],
        "is_global_admin": has_permission(principal, "admin"),
        "requested_organization_id": organization_id,
    }


SCOPE_FORBIDDEN_DETAIL = (
    "No tienes una membresía activa en la organización del lago de la escena."
)


def _to_http(exc: Exception) -> HTTPException:
    if isinstance(exc, service_observations.SceneNotFoundError):
        return HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="La escena no existe o su lago no está activo.",
        )
    if isinstance(exc, service_observations.SampleNotFoundError):
        return HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="La muestra no existe."
        )
    if isinstance(exc, service_observations.SampleOutsideSceneLakeError):
        return HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="La muestra no pertenece al lago de la escena.",
        )
    return HTTPException(
        status_code=status.HTTP_403_FORBIDDEN, detail=SCOPE_FORBIDDEN_DETAIL
    )


_HANDLED = (
    service_observations.SceneNotFoundError,
    service_observations.SampleNotFoundError,
    service_observations.SampleOutsideSceneLakeError,
    service_observations.OrganizationScopeError,
)


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=SpectralObservationResponse,
    responses={**COMMON_ERRORS},
)
def create_observation(
    payload: SpectralObservationCreate,
    organization_id: OrganizationHeader = None,
    principal: dict = Depends(get_current_principal),  # noqa: B008
) -> dict[str, Any]:
    # Alta de una observación espectral en la organización del lago de la escena.
    try:
        return service_observations.create_observation(
            payload, **_access(principal, organization_id)
        )
    except _HANDLED as exc:
        raise _to_http(exc) from None


@router.get(
    "",
    response_model=list[SpectralObservationResponse],
    responses={**COMMON_ERRORS},
)
def list_observations(
    scene_id: Annotated[UUID, Query(description="ID de la escena")],
    sample_id: Annotated[UUID, Query(description="ID de la muestra")],
    organization_id: OrganizationHeader = None,
    principal: dict = Depends(get_current_principal),  # noqa: B008
) -> list[dict[str, Any]]:
    # Observaciones de una escena y una muestra; `[]` si no hay filas.
    try:
        return service_observations.list_observations(
            scene_id=scene_id,
            sample_id=sample_id,
            **_access(principal, organization_id),
        )
    except _HANDLED as exc:
        raise _to_http(exc) from None
