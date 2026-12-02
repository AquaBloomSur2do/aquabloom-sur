"""Versiones de recursos de biblioteca sobre PostgreSQL (`ENDPOINTS_API.md`, Biblioteca).

- `GET /api/v1/library/resources/{resource_id}/versions`: 200 `VersionListOutput`.
- `POST /api/v1/library/resources/{resource_id}/versions`: 201 `VersionOutput`.
- `GET /api/v1/library/resources/{resource_id}/versions/{version_id}`: 200 `VersionOutput`.
- `PATCH /api/v1/library/resources/{resource_id}/versions/{version_id}`: 200 `VersionOutput`.
"""

from __future__ import annotations

from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Request, status
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from apps.api.app.core.auth import get_current_principal
from apps.api.app.core.handlers import (
    build_error_response,
    resolve_request_correlation_id,
)
from apps.api.app.domains.library import versions_service_library as service
from apps.api.app.domains.library.access_service_library import LibraryRuleError
from apps.api.app.domains.library.versions_schemas_library import (
    VersionEdit,
    VersionInput,
    VersionListOutput,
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


@router.get(
    "/resources/{resource_id}/versions",
    response_model=VersionListOutput,
    responses={
        404: _rule_error_body("Recurso sin versiones visibles.", "not_found"),
    },
)
async def list_library_resource_versions(
    resource_id: UUID,
    request: Request,
    principal: Annotated[dict[str, Any], Depends(get_current_principal)],
) -> Any:
    try:
        return await run_in_threadpool(
            service.list_versions, resource_id, principal=principal
        )
    except LibraryRuleError as exc:
        return _rule_error_response(request, exc)


@router.post(
    "/resources/{resource_id}/versions",
    response_model=VersionOutput,
    status_code=status.HTTP_201_CREATED,
    responses={
        400: _rule_error_body("Lago no disponible.", "invalid_request"),
        403: _rule_error_body(
            "Solo el propietario autor puede crear versiones.", "forbidden"
        ),
        404: _rule_error_body("Recurso o versión visible ausente.", "not_found"),
        409: _rule_error_body("Límite de versiones alcanzado.", "version_conflict"),
        429: {
            "description": "Límite de escrituras de biblioteca; incluye Retry-After."
        },
    },
)
async def create_library_resource_version(
    resource_id: UUID,
    payload: VersionInput,
    request: Request,
    principal: Annotated[dict[str, Any], Depends(get_current_principal)],
) -> Any:
    try:
        return await run_in_threadpool(
            service.create_version,
            resource_id,
            payload,
            principal=principal,
            correlation_id=resolve_request_correlation_id(request),
        )
    except LibraryRuleError as exc:
        return _rule_error_response(request, exc)


@router.get(
    "/resources/{resource_id}/versions/{version_id}",
    response_model=VersionOutput,
    responses={
        404: _rule_error_body("Versión ausente o sin visibilidad.", "not_found"),
    },
)
async def get_library_resource_version(
    resource_id: UUID,
    version_id: UUID,
    request: Request,
    principal: Annotated[dict[str, Any], Depends(get_current_principal)],
) -> Any:
    try:
        return await run_in_threadpool(
            service.get_version, resource_id, version_id, principal=principal
        )
    except LibraryRuleError as exc:
        return _rule_error_response(request, exc)


@router.patch(
    "/resources/{resource_id}/versions/{version_id}",
    response_model=VersionOutput,
    responses={
        400: _rule_error_body("Lago no disponible.", "invalid_request"),
        403: _rule_error_body(
            "Solo el propietario autor puede editar versiones.", "forbidden"
        ),
        404: _rule_error_body("Versión ausente o sin visibilidad.", "not_found"),
        409: _rule_error_body(
            "Estado no editable o revisión obsoleta.", "version_conflict"
        ),
        429: {
            "description": "Límite de escrituras de biblioteca; incluye Retry-After."
        },
    },
)
async def update_library_resource_version(
    resource_id: UUID,
    version_id: UUID,
    payload: VersionEdit,
    request: Request,
    principal: Annotated[dict[str, Any], Depends(get_current_principal)],
) -> Any:
    try:
        return await run_in_threadpool(
            service.update_version,
            resource_id,
            version_id,
            payload,
            principal=principal,
            correlation_id=resolve_request_correlation_id(request),
        )
    except LibraryRuleError as exc:
        return _rule_error_response(request, exc)
