"""Controlador HTTP FastAPI para decisiones de revisión de versiones de biblioteca."""

from typing import Annotated, NoReturn
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status

from apps.api.app.core.auth import verify_supabase_jwt
from apps.api.app.core.database import supabase
from apps.api.app.domains.library.version_reviews_domain_library import (
    LibraryVersionNotFoundError,
    LibraryVersionReviewConflictError,
    LibraryVersionReviewDomainError,
    LibraryVersionReviewForbiddenError,
    LibraryVersionReviewPersistenceError,
    LibraryVersionReviewValidationError,
)
from apps.api.app.domains.library.version_reviews_schemas_library import (
    LibraryVersionReviewCreate,
    LibraryVersionReviewResponse,
)
from apps.api.app.domains.library.version_reviews_service_library import (
    decide_library_version_review_service,
)

router = APIRouter(prefix="/api/v1/library", tags=["Library"])


def _require_database():
    if supabase is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Servicio de base de datos no disponible",
        )
    return supabase


def _extract_reviewer_id(current_user: dict) -> UUID:
    raw_sub = current_user.get("sub") if isinstance(current_user, dict) else None
    if not isinstance(raw_sub, str) or not raw_sub.strip():
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="No se pudo identificar al revisor autenticado.",
        )
    try:
        return UUID(raw_sub.strip())
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="El identificador del revisor autenticado no es válido.",
        ) from exc


def _raise_http_error(exc: LibraryVersionReviewDomainError) -> NoReturn:
    if isinstance(exc, LibraryVersionReviewForbiddenError):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc
    if isinstance(exc, LibraryVersionNotFoundError):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    if isinstance(exc, LibraryVersionReviewConflictError):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    if isinstance(exc, LibraryVersionReviewValidationError):
        raise HTTPException(
            status_code=getattr(status, "HTTP_422_UNPROCESSABLE_CONTENT", 422),
            detail=str(exc),
        ) from exc
    if isinstance(exc, LibraryVersionReviewPersistenceError):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    raise HTTPException(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        detail=str(exc),
    ) from exc


@router.post(
    "/versions/{version_id}/reviews",
    response_model=LibraryVersionReviewResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_library_version_review(
    version_id: UUID,
    payload: LibraryVersionReviewCreate,
    current_user: Annotated[dict, Depends(verify_supabase_jwt)],
):
    """Registra la decisión de revisión sobre una versión de biblioteca en submitted."""
    reviewer_id = _extract_reviewer_id(current_user)
    db = _require_database()
    try:
        return decide_library_version_review_service(
            db,
            version_id=version_id,
            reviewer_id=reviewer_id,
            decision=payload.decision,
            reason=payload.reason,
        )
    except LibraryVersionReviewDomainError as exc:
        _raise_http_error(exc)
