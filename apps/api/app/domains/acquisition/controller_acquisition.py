"""Endpoints REST para adquisición satelital sobre PostgreSQL."""

from __future__ import annotations

from collections.abc import Callable, Coroutine
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response, status
from fastapi.routing import APIRoute

from apps.api.app.core.auth import get_current_principal
from apps.api.app.core.handlers import build_error_response
from apps.api.app.domains.acquisition import service_acquisition
from apps.api.app.domains.acquisition.schemas_acquisition import (
    AcquisitionInput,
    AcquisitionJobOutput,
    AcquisitionListOutput,
    AcquisitionStatusOutput,
)

NO_STORE_HEADERS = {"Cache-Control": "no-store"}
QUOTA_EXCEEDED_HEADERS = {"Cache-Control": "no-store", "Retry-After": "3600"}


class NoStoreRoute(APIRoute):
    """Asegura `Cache-Control: no-store` en las respuestas del dominio."""

    def get_route_handler(
        self,
    ) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        original_route_handler = super().get_route_handler()

        async def custom_route_handler(request: Request) -> Response:
            response = await original_route_handler(request)
            response.headers.setdefault("Cache-Control", "no-store")
            return response

        return custom_route_handler


router = APIRouter(
    prefix="/api/v1",
    tags=["Satellite Acquisition"],
    route_class=NoStoreRoute,
)

_ENQUEUE_RESPONSES: dict[int | str, dict[str, Any]] = {
    401: {"description": "No autenticado."},
    403: {"description": "Rol sin permisos para solicitar adquisición satelital."},
    409: {"description": "Conflicto de idempotencia o trabajo activo/solapado."},
    429: {"description": "Cuota diaria de solicitudes agotada."},
    503: {"description": "Worker satelital o base de datos no disponibles."},
}


def _to_http_exception(exc: Exception) -> HTTPException:
    if isinstance(exc, service_acquisition.ForbiddenAcquisitionRoleError):
        return HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No tienes permisos para solicitar adquisición satelital.",
            headers=NO_STORE_HEADERS,
        )
    if isinstance(exc, service_acquisition.LakeNotFoundError):
        return HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="El lago solicitado no existe o no está activo.",
            headers=NO_STORE_HEADERS,
        )
    if isinstance(exc, service_acquisition.IdempotencyConflictError):
        return HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="La clave de idempotencia ya fue utilizada con otro período.",
            headers=NO_STORE_HEADERS,
        )
    if isinstance(exc, service_acquisition.ActiveJobConflictError):
        return HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Ya existe un trabajo activo o solapado para este lago.",
            headers=NO_STORE_HEADERS,
        )
    if isinstance(exc, service_acquisition.DailyQuotaExceededError):
        return HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Has alcanzado el límite diario de trabajos de adquisición.",
            headers=QUOTA_EXCEEDED_HEADERS,
        )
    raise exc


_HANDLED_HTTP_ERRORS = (
    service_acquisition.ForbiddenAcquisitionRoleError,
    service_acquisition.LakeNotFoundError,
    service_acquisition.IdempotencyConflictError,
    service_acquisition.ActiveJobConflictError,
    service_acquisition.DailyQuotaExceededError,
)


@router.get(
    "/satellite-acquisition/status",
    response_model=AcquisitionStatusOutput,
    responses={
        401: {"description": "No autenticado."},
        503: {"description": "Base de datos no disponible."},
    },
)
def get_satellite_acquisition_status(
    response: Response,
    principal: dict[str, Any] = Depends(get_current_principal),  # noqa: B008
) -> dict[str, Any]:
    response.headers["Cache-Control"] = "no-store"
    return service_acquisition.get_acquisition_status(
        user_id=principal["user_id"],
        role=principal.get("role"),
    )


@router.post(
    "/lakes/{lake_id}/satellite-jobs",
    response_model=AcquisitionJobOutput,
    status_code=status.HTTP_202_ACCEPTED,
    responses=_ENQUEUE_RESPONSES,
)
def create_lake_satellite_job(
    lake_id: str,
    payload: AcquisitionInput,
    request: Request,
    response: Response,
    idempotency_key: Annotated[
        UUID,
        Header(
            alias="X-Idempotency-Key",
            description="Identificador UUID obligatorio para idempotencia.",
        ),
    ],
    principal: dict[str, Any] = Depends(get_current_principal),  # noqa: B008
) -> Any:
    response.headers["Cache-Control"] = "no-store"
    try:
        return service_acquisition.enqueue_satellite_job(
            payload,
            raw_lake_id=lake_id,
            user_id=principal["user_id"],
            role=principal.get("role"),
            idempotency_key=idempotency_key,
        )
    except service_acquisition.WorkerUnavailableError:
        return build_error_response(
            request,
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            error="ServiceUnavailable",
            message="El servicio de adquisición satelital no está disponible.",
            headers=NO_STORE_HEADERS,
        )
    except _HANDLED_HTTP_ERRORS as exc:
        raise _to_http_exception(exc) from None


@router.get(
    "/lakes/{lake_id}/satellite-jobs",
    response_model=AcquisitionListOutput,
    responses={
        401: {"description": "No autenticado."},
        503: {"description": "Base de datos no disponible."},
    },
)
def list_lake_satellite_jobs(
    lake_id: str,
    response: Response,
    principal: dict[str, Any] = Depends(get_current_principal),  # noqa: B008
) -> dict[str, Any]:
    _ = principal
    response.headers["Cache-Control"] = "no-store"
    items = service_acquisition.list_lake_satellite_jobs(raw_lake_id=lake_id)
    return {"items": items}
