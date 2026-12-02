"""Recursos de biblioteca sobre PostgreSQL (`ENDPOINTS_API.md`, sección Biblioteca).

- `POST /api/v1/library/resources`: 201 `VersionOutput`.
- `GET /api/v1/library/resources`: 200 `ResourceListOutput`.
- `GET /api/v1/library/resources/{resource_id}`: 200 `VersionOutput`.

Sin `X-Organization-ID`: la organización va en el cuerpo del alta y la visibilidad sale de
las membresías efectivas del usuario. Los errores de reglas responden
`{"error": "<código>", "message", "correlation_id"}` con `invalid_request`, `forbidden`,
`not_found` o `version_conflict`.
"""

from __future__ import annotations

from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, status
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from apps.api.app.core.auth import get_current_principal
from apps.api.app.core.handlers import (
    build_error_response,
    resolve_request_correlation_id,
)
from apps.api.app.domains.library import resources_service_library as service
from apps.api.app.domains.library.access_service_library import LibraryRuleError
from apps.api.app.domains.library.resources_schemas_library import (
    ResourceInput,
    ResourceListOutput,
    VersionOutput,
)

router = APIRouter(prefix="/api/v1/library", tags=["Library"])


def _rule_error_body(description: str, code: str) -> dict[str, Any]:
    return {
        "description": description,
        "content": {
            "application/json": {
                "example": {
                    "error": code,
                    "message": description,
                    "correlation_id": "56b61000-9d1e-4c71-af3b-000000000032",
                }
            }
        },
    }


def _rule_error_response(request: Request, exc: LibraryRuleError) -> JSONResponse:
    return build_error_response(
        request,
        status_code=exc.status_code,
        error=exc.code,
        message=exc.message,
    )


@router.post(
    "/resources",
    response_model=VersionOutput,
    status_code=status.HTTP_201_CREATED,
    responses={
        400: _rule_error_body("Lago no disponible.", "invalid_request"),
        403: _rule_error_body("Sin permiso de autor de biblioteca.", "forbidden"),
        409: _rule_error_body("Límite de recursos alcanzado.", "version_conflict"),
        429: {
            "description": "Límite de escrituras de biblioteca; incluye Retry-After."
        },
    },
)
async def create_library_resource(
    payload: ResourceInput,
    request: Request,
    principal: Annotated[dict[str, Any], Depends(get_current_principal)],
) -> Any:
    try:
        return await run_in_threadpool(
            service.create_resource,
            payload,
            principal=principal,
            correlation_id=resolve_request_correlation_id(request),
        )
    except LibraryRuleError as exc:
        return _rule_error_response(request, exc)


@router.get("/resources", response_model=ResourceListOutput)
async def list_library_resources(
    principal: Annotated[dict[str, Any], Depends(get_current_principal)],
    lake_id: Annotated[UUID | None, Query(description="Filtra por lago.")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0, le=50000)] = 0,
) -> Any:
    return await run_in_threadpool(
        service.list_resources,
        principal=principal,
        lake_id=lake_id,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/resources/{resource_id}",
    response_model=VersionOutput,
    responses={
        404: _rule_error_body("Recurso o versión visible ausente.", "not_found")
    },
)
async def get_library_resource(
    resource_id: UUID,
    request: Request,
    principal: Annotated[dict[str, Any], Depends(get_current_principal)],
) -> Any:
    try:
        return await run_in_threadpool(
            service.get_resource, resource_id, principal=principal
        )
    except LibraryRuleError as exc:
        return _rule_error_response(request, exc)
