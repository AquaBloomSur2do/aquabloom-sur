from __future__ import annotations

from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Request, status
from fastapi.concurrency import run_in_threadpool

from apps.api.app.core.auth import get_current_principal
from apps.api.app.core.handlers import (
    resolve_request_correlation_id,
)
from apps.api.app.core.security_guards import require_recent_mfa
from apps.api.app.domains.library import moderation_service_library as service
from apps.api.app.domains.library.access_service_library import LibraryRuleError
from apps.api.app.domains.library.errors_controller_library import (
    rule_error_body,
    rule_error_response,
)
from apps.api.app.domains.library.moderation_schemas_library import (
    AuditListOutput,
    ResolveReportInput,
    ResourceReportInput,
    ResourceReportListOutput,
    ResourceReportOutput,
)

router = APIRouter(prefix="/api/v1/library", tags=["Library"])


@router.get(
    "/resources/{resource_id}/audit",
    response_model=AuditListOutput,
    responses={
        403: rule_error_body(
            "Requiere rol admin en la organización del recurso.", "forbidden"
        ),
        404: rule_error_body("Recurso no encontrado.", "not_found"),
    },
)
async def list_library_resource_audit(
    resource_id: UUID,
    request: Request,
    principal: Annotated[dict[str, Any], Depends(get_current_principal)],
) -> Any:
    try:
        return await run_in_threadpool(
            service.get_resource_audit, resource_id, principal=principal
        )
    except LibraryRuleError as exc:
        return rule_error_response(request, exc)


@router.post(
    "/resources/{resource_id}/versions/{version_id}/reports",
    response_model=ResourceReportOutput,
    status_code=status.HTTP_201_CREATED,
    responses={
        404: rule_error_body("Recurso o versión no disponible.", "not_found"),
        409: rule_error_body(
            "Versión no publicada o reporte abierto duplicado.", "version_conflict"
        ),
        429: {
            "description": "Límite de escrituras de biblioteca; incluye Retry-After."
        },
    },
)
async def create_library_version_report(
    resource_id: UUID,
    version_id: UUID,
    payload: ResourceReportInput,
    request: Request,
    principal: Annotated[dict[str, Any], Depends(get_current_principal)],
) -> Any:
    try:
        return await run_in_threadpool(
            service.create_version_report,
            resource_id,
            version_id,
            payload,
            principal=principal,
            correlation_id=resolve_request_correlation_id(request),
        )
    except LibraryRuleError as exc:
        return rule_error_response(request, exc)


@router.get(
    "/resources/{resource_id}/reports",
    response_model=ResourceReportListOutput,
    responses={
        403: rule_error_body(
            "Requiere rol admin en la organización del recurso.", "forbidden"
        ),
        404: rule_error_body("Recurso no encontrado.", "not_found"),
    },
)
async def list_library_resource_reports(
    resource_id: UUID,
    request: Request,
    principal: Annotated[dict[str, Any], Depends(get_current_principal)],
) -> Any:
    try:
        return await run_in_threadpool(
            service.get_resource_reports, resource_id, principal=principal
        )
    except LibraryRuleError as exc:
        return rule_error_response(request, exc)


@router.post(
    "/resource-reports/{report_id}/resolve",
    response_model=ResourceReportOutput,
    dependencies=[Depends(require_recent_mfa())],
    responses={
        401: {"description": "Requiere sesión verificada con segundo factor reciente."},
        403: rule_error_body(
            "Requiere rol admin en la organización y acceso a la versión.", "forbidden"
        ),
        404: rule_error_body("Reporte no encontrado.", "not_found"),
        409: rule_error_body("El reporte ya fue resuelto.", "version_conflict"),
        429: {
            "description": "Límite de escrituras de biblioteca; incluye Retry-After."
        },
    },
)
async def resolve_library_resource_report(
    report_id: UUID,
    payload: ResolveReportInput,
    request: Request,
    principal: Annotated[dict[str, Any], Depends(get_current_principal)],
) -> Any:
    try:
        return await run_in_threadpool(
            service.resolve_report,
            report_id,
            payload,
            principal=principal,
            correlation_id=resolve_request_correlation_id(request),
        )
    except LibraryRuleError as exc:
        return rule_error_response(request, exc)
