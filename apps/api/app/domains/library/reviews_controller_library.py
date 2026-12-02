"""Revisión y publicación de biblioteca sobre PostgreSQL (`ENDPOINTS_API.md`, Biblioteca).

- `POST /api/v1/library/resources/{resource_id}/versions/{version_id}/reviews`:
  201 `ReviewOutput`; 403, 404, 409, 422, 429.
- `GET /api/v1/library/resources/{resource_id}/versions/{version_id}/reviews`:
  200 `ReviewListOutput`; 403, 404.
- `POST /api/v1/library/reviews/{review_id}/decision`: 200 `ReviewOutput`; MFA reciente
  en producción; 403 (sin permiso o autoaprobación), 404, 409, 422, 429.
- `POST /api/v1/library/resources/{resource_id}/versions/{version_id}/withdraw`:
  200 `VersionOutput`; 403, 404, 409, 422, 429.
- `POST /api/v1/library/resources/{resource_id}/versions/{version_id}/publish`:
  200 `VersionOutput`; MFA reciente en producción; 403, 404, 409, 422, 429.

Los errores de reglas responden `{"error": "<código>", "message", "correlation_id"}`
igual que el resto de la biblioteca.
"""

from __future__ import annotations

from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Request, status
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from apps.api.app.core.auth import get_current_principal, get_current_user
from apps.api.app.core.config import settings
from apps.api.app.core.handlers import (
    build_error_response,
    resolve_request_correlation_id,
)
from apps.api.app.core.security_guards import require_recent_mfa
from apps.api.app.domains.library import reviews_service_library as service
from apps.api.app.domains.library.access_service_library import LibraryRuleError
from apps.api.app.domains.library.reviews_schemas_library import (
    PublishInput,
    ReviewDecision,
    ReviewListOutput,
    ReviewOutput,
    RevisionInput,
    VersionOutput,
)

router = APIRouter(prefix="/api/v1/library", tags=["Library"])

VERSION_PATH = "/resources/{resource_id}/versions/{version_id}"

RATE_LIMIT_RESPONSE = {
    "description": "Límite de escrituras de biblioteca; incluye Retry-After."
}
MFA_RESPONSE = {
    "description": (
        "En producción, sesión sin segundo factor verificado en los últimos 5 minutos "
        "(`MFA_REQUIRED` o `MFA_NOT_RECENT`)."
    )
}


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
        request, status_code=exc.status_code, error=exc.code, message=exc.message
    )


def is_production() -> bool:
    """`ENVIRONMENT=production`: decidir y publicar exigen MFA reciente."""
    return settings.environment.strip().lower() == "production"


def require_recent_mfa_in_production(
    current_user: Annotated[dict[str, Any], Depends(get_current_user)],
) -> None:
    """Contrato: "MFA reciente en producción"; fuera de producción basta la sesión."""
    if is_production():
        require_recent_mfa()(current_user)


@router.post(
    f"{VERSION_PATH}/reviews",
    response_model=ReviewOutput,
    status_code=status.HTTP_201_CREATED,
    responses={
        403: _rule_error_body(
            "Solo el propietario autor puede pedir revisión.", "forbidden"
        ),
        404: _rule_error_body("Versión ausente o sin visibilidad.", "not_found"),
        409: _rule_error_body(
            "Estado, revisión obsoleta o versión sin archivo.", "version_conflict"
        ),
        429: RATE_LIMIT_RESPONSE,
    },
)
async def request_library_review(
    resource_id: UUID,
    version_id: UUID,
    payload: RevisionInput,
    request: Request,
    principal: Annotated[dict[str, Any], Depends(get_current_principal)],
) -> Any:
    try:
        return await run_in_threadpool(
            service.request_review,
            resource_id,
            version_id,
            payload,
            principal=principal,
            correlation_id=resolve_request_correlation_id(request),
        )
    except LibraryRuleError as exc:
        return _rule_error_response(request, exc)


@router.get(
    f"{VERSION_PATH}/reviews",
    response_model=ReviewListOutput,
    responses={
        403: _rule_error_body(
            "Solo el propietario o un revisor de la organización.", "forbidden"
        ),
        404: _rule_error_body("Versión ausente o sin visibilidad.", "not_found"),
    },
)
async def list_library_reviews(
    resource_id: UUID,
    version_id: UUID,
    request: Request,
    principal: Annotated[dict[str, Any], Depends(get_current_principal)],
) -> Any:
    try:
        return await run_in_threadpool(
            service.list_reviews, resource_id, version_id, principal=principal
        )
    except LibraryRuleError as exc:
        return _rule_error_response(request, exc)


@router.post(
    "/reviews/{review_id}/decision",
    response_model=ReviewOutput,
    dependencies=[Depends(require_recent_mfa_in_production)],
    responses={
        401: MFA_RESPONSE,
        403: _rule_error_body("Sin permiso de revisor o autoaprobación.", "forbidden"),
        404: _rule_error_body(
            "Revisión o versión ausente o sin visibilidad.", "not_found"
        ),
        409: _rule_error_body(
            "Revisión no pendiente, versión fuera de revisión o revisión obsoleta.",
            "version_conflict",
        ),
        429: RATE_LIMIT_RESPONSE,
    },
)
async def decide_library_review(
    review_id: UUID,
    payload: ReviewDecision,
    request: Request,
    principal: Annotated[dict[str, Any], Depends(get_current_principal)],
) -> Any:
    try:
        return await run_in_threadpool(
            service.decide_review,
            review_id,
            payload,
            principal=principal,
            correlation_id=resolve_request_correlation_id(request),
        )
    except LibraryRuleError as exc:
        return _rule_error_response(request, exc)


@router.post(
    f"{VERSION_PATH}/withdraw",
    response_model=VersionOutput,
    responses={
        403: _rule_error_body(
            "Solo el propietario autor puede retirar la revisión.", "forbidden"
        ),
        404: _rule_error_body("Versión ausente o sin visibilidad.", "not_found"),
        409: _rule_error_body(
            "La versión no está en revisión o la revisión no coincide.",
            "version_conflict",
        ),
        429: RATE_LIMIT_RESPONSE,
    },
)
async def withdraw_library_review(
    resource_id: UUID,
    version_id: UUID,
    payload: RevisionInput,
    request: Request,
    principal: Annotated[dict[str, Any], Depends(get_current_principal)],
) -> Any:
    try:
        return await run_in_threadpool(
            service.withdraw_review,
            resource_id,
            version_id,
            payload,
            principal=principal,
            correlation_id=resolve_request_correlation_id(request),
        )
    except LibraryRuleError as exc:
        return _rule_error_response(request, exc)


@router.post(
    f"{VERSION_PATH}/publish",
    response_model=VersionOutput,
    dependencies=[Depends(require_recent_mfa_in_production)],
    responses={
        401: MFA_RESPONSE,
        403: _rule_error_body(
            "Solo un administrador de la organización puede publicar.", "forbidden"
        ),
        404: _rule_error_body("Versión ausente o sin visibilidad.", "not_found"),
        409: _rule_error_body(
            "Selección, estado o revisión no coinciden.", "version_conflict"
        ),
        429: RATE_LIMIT_RESPONSE,
    },
)
async def publish_library_version(
    resource_id: UUID,
    version_id: UUID,
    payload: PublishInput,
    request: Request,
    principal: Annotated[dict[str, Any], Depends(get_current_principal)],
) -> Any:
    try:
        return await run_in_threadpool(
            service.publish_version,
            resource_id,
            version_id,
            payload,
            principal=principal,
            correlation_id=resolve_request_correlation_id(request),
        )
    except LibraryRuleError as exc:
        return _rule_error_response(request, exc)
