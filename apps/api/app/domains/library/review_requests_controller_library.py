"""Controlador HTTP FastAPI para solicitudes de revisión de biblioteca."""

from typing import Annotated, NoReturn
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status

from apps.api.app.core.auth import verify_supabase_jwt
from apps.api.app.core.database import supabase
from apps.api.app.domains.library.review_requests_domain_library import (
    LibraryReviewAccessDeniedError,
    LibraryReviewDomainError,
    LibraryReviewDuplicateConflictError,
    LibraryReviewPersistenceError,
    LibraryReviewStateConflictError,
    LibraryReviewValidationError,
    LibraryReviewVersionNotFoundError,
)
from apps.api.app.domains.library.review_requests_schemas_library import (
    ResourceReviewRequestCreate,
    ResourceReviewRequestResponse,
)
from apps.api.app.domains.library.review_requests_service_library import (
    create_library_review_request_service,
    list_library_review_requests_service,
)

router = APIRouter(prefix="/api/v1/library", tags=["Library"])


def _require_database():
    if supabase is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Servicio de base de datos no disponible",
        )
    return supabase


def _extract_authenticated_user_id(current_user: dict) -> UUID:
    raw_sub = current_user.get("sub") if isinstance(current_user, dict) else None
    if not isinstance(raw_sub, str) or not raw_sub.strip():
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="No se pudo identificar al usuario autenticado.",
        )
    try:
        return UUID(raw_sub.strip())
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="El identificador del usuario autenticado no es válido.",
        ) from exc


def _raise_http_from_review_domain_error(exc: LibraryReviewDomainError) -> NoReturn:
    if isinstance(exc, LibraryReviewAccessDeniedError):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc
    if isinstance(exc, LibraryReviewVersionNotFoundError):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    if isinstance(
        exc,
        (LibraryReviewStateConflictError, LibraryReviewDuplicateConflictError),
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    if isinstance(exc, LibraryReviewValidationError):
        raise HTTPException(
            status_code=getattr(status, "HTTP_422_UNPROCESSABLE_CONTENT", 422),
            detail=str(exc),
        ) from exc
    if isinstance(exc, LibraryReviewPersistenceError):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    raise HTTPException(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        detail=str(exc),
    ) from exc


@router.post(
    "/review-requests",
    response_model=ResourceReviewRequestResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_resource_review_request(
    payload: ResourceReviewRequestCreate,
    current_user: Annotated[dict, Depends(verify_supabase_jwt)],
):
    """Registra una solicitud de revisión para una versión de biblioteca en borrador."""
    author_id = _extract_authenticated_user_id(current_user)
    db = _require_database()
    try:
        return create_library_review_request_service(
            db,
            version_id=payload.version_id,
            author_id=author_id,
            notes=payload.notes,
        )
    except LibraryReviewDomainError as exc:
        _raise_http_from_review_domain_error(exc)


@router.get(
    "/versions/{version_id}/review-requests",
    response_model=list[ResourceReviewRequestResponse],
    status_code=status.HTTP_200_OK,
)
def list_version_review_requests(
    version_id: UUID,
    current_user: Annotated[dict, Depends(verify_supabase_jwt)],
):
    """Lista las solicitudes de revisión de una versión de biblioteca ordenadas por fecha."""
    requester_id = _extract_authenticated_user_id(current_user)
    db = _require_database()
    try:
        return list_library_review_requests_service(
            db,
            version_id=version_id,
            requester_id=requester_id,
        )
    except LibraryReviewDomainError as exc:
        _raise_http_from_review_domain_error(exc)
