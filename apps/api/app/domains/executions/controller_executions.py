"""Controlador REST para trabajos de ejecución científica en PostgreSQL."""

from __future__ import annotations

from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response, status

from apps.api.app.core.auth import get_current_user
from apps.api.app.core.dependencies import require_internal_service
from apps.api.app.domains.executions.schemas_executions import (
    JobCreate,
    JobResponse,
    JobStatus,
)
from apps.api.app.domains.executions.service_executions import (
    create_execution_job_service,
    get_job_status_service,
)

router = APIRouter(prefix="/api/v1/executions", tags=["Executions"])

JOB_ACCESS_ERROR_RESPONSES = {
    401: {"description": "Usuario no autenticado o token inválido."},
    403: {"description": "Sin membresía activa en la organización solicitada."},
    404: {"description": "Trabajo no encontrado en la organización indicada."},
    503: {"description": "Servicio de base de datos no disponible."},
}

JOB_CREATE_ERROR_RESPONSES = {
    401: {"description": "Credencial interna o token de usuario ausente o inválido."},
    403: {"description": "Sin membresía activa en la organización solicitada."},
    404: {"description": "Versión del dataset no encontrada en la organización."},
    409: {
        "description": (
            "Versión no publicada o clave de idempotencia reutilizada con otro contenido."
        )
    },
    503: {"description": "Base de datos o autenticación interna no disponible."},
}


@router.get(
    "/{job_id}",
    response_model=JobStatus,
    status_code=status.HTTP_200_OK,
    summary="Consultar estado y resultado de un trabajo científico",
    responses=JOB_ACCESS_ERROR_RESPONSES,
)
def get_execution_job_status(
    job_id: UUID,
    response: Response,
    organization_id: Annotated[UUID, Header(alias="X-Organization-ID")],
    current_user: Annotated[dict[str, Any], Depends(get_current_user)],
) -> JobStatus:
    response.headers["Cache-Control"] = "no-store"
    return get_job_status_service(
        job_id=job_id,
        user_id=current_user["id"],
        organization_id=organization_id,
    )


@router.post(
    "/",
    response_model=JobResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Crear un trabajo científico asíncrono (uso interno entre servicios)",
    dependencies=[Depends(require_internal_service)],
    responses=JOB_CREATE_ERROR_RESPONSES,
)
def create_execution_job(
    payload: JobCreate,
    request: Request,
    response: Response,
    organization_id: Annotated[UUID, Header(alias="X-Organization-ID")],
    current_user: Annotated[dict[str, Any], Depends(get_current_user)],
    x_idempotency_key: Annotated[
        str | None, Header(alias="X-Idempotency-Key", max_length=255)
    ] = None,
) -> JobResponse:
    idempotency_key = (
        x_idempotency_key.strip() if x_idempotency_key is not None else None
    )
    if idempotency_key == "":
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="La clave de idempotencia no puede estar vacía.",
        )

    response.headers["Cache-Control"] = "no-store"
    return create_execution_job_service(
        payload=payload,
        user_id=current_user["id"],
        organization_id=organization_id,
        idempotency_key=idempotency_key,
        correlation_id=getattr(request.state, "correlation_id", None),
    )
