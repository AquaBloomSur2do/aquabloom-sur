"""Acceso a datos en el esquema library para decisiones de revisión."""

from typing import Any, NoReturn
from uuid import UUID

from apps.api.app.domains.library.version_reviews_domain_library import (
    REQUIRED_REVIEWABLE_VERSION_STATUS,
    LibraryVersionNotFoundError,
    LibraryVersionReviewConflictError,
    LibraryVersionReviewForbiddenError,
    LibraryVersionReviewPersistenceError,
    LibraryVersionReviewValidationError,
)

try:
    from postgrest.exceptions import APIError
except (ImportError, ModuleNotFoundError):
    try:
        from supabase.lib.client_options import APIError
    except (ImportError, ModuleNotFoundError):

        class APIError(Exception):
            """Fallback de APIError cuando PostgREST no está disponible."""

            code: str = "500"

            def __init__(self, error: object = None):
                super().__init__(error)
                if isinstance(error, dict):
                    self.code = str(error.get("code", self.code))


DB_CLIENT_ERRORS = (APIError, OSError, RuntimeError, LookupError)

def _translate_version_review_db_error(exc: Exception) -> NoReturn:
    """Traduce errores de PostgREST/PostgreSQL a excepciones de dominio."""
    error_code = str(getattr(exc, "code", ""))
    if error_code == "23505":
        raise LibraryVersionReviewConflictError(
            "Ya existe una decisión registrada para esta versión en conflicto."
        ) from exc
    if error_code in {"23503", "PGRST116"}:
        raise LibraryVersionNotFoundError(
            "La versión de biblioteca solicitada no existe."
        ) from exc
    if error_code == "23514":
        raise LibraryVersionReviewValidationError(
            "Los datos incumplen las restricciones de integridad en base de datos."
        ) from exc
    if error_code == "42501":
        raise LibraryVersionReviewForbiddenError(
            "No tienes permiso para decidir esta versión."
        ) from exc
    if error_code == "P0001":
        raise LibraryVersionReviewConflictError(
            "La versión ya no tiene una solicitud activa en estado 'submitted'."
        ) from exc
    raise LibraryVersionReviewPersistenceError(
        "No se pudo completar la operación de revisión en el dominio library."
    ) from exc


def find_version_for_review(
    client: Any,
    version_id: UUID | str,
) -> dict[str, Any] | None:
    """Consulta la versión de biblioteca por identificador."""
    try:
        response = (
            client.schema("library")
            .table("resource_versions")
            .select("id, resource_id, status")
            .eq("id", str(version_id))
            .limit(1)
            .execute()
        )
    except DB_CLIENT_ERRORS as exc:
        _translate_version_review_db_error(exc)

    rows = getattr(response, "data", None) or []
    return dict(rows[0]) if rows else None


def find_parent_resource_for_version(
    client: Any,
    resource_id: UUID | str,
) -> dict[str, Any] | None:
    """Consulta el recurso padre para determinar su organización propietaria."""
    try:
        response = (
            client.schema("library")
            .table("resources")
            .select("id, owner_organization_id")
            .eq("id", str(resource_id))
            .limit(1)
            .execute()
        )
    except DB_CLIENT_ERRORS as exc:
        _translate_version_review_db_error(exc)

    rows = getattr(response, "data", None) or []
    return dict(rows[0]) if rows else None


def find_active_membership(
    client: Any,
    organization_id: str,
    user_id: UUID | str,
) -> dict[str, Any] | None:
    """Verifica la membresía activa del usuario en la organización."""
    try:
        response = (
            client.table("memberships")
            .select("id, organization_id, user_id, role, status")
            .eq("organization_id", str(organization_id))
            .eq("user_id", str(user_id))
            .eq("status", "active")
            .limit(1)
            .execute()
        )
    except DB_CLIENT_ERRORS as exc:
        _translate_version_review_db_error(exc)

    rows = getattr(response, "data", None) or []
    return dict(rows[0]) if rows else None


def find_latest_submitted_request_author(
    client: Any,
    version_id: UUID | str,
) -> str | None:
    """Busca el autor de la solicitud abierta en estado submitted si existe."""
    try:
        response = (
            client.schema("library")
            .table("resource_review_requests")
            .select("author_id, status, created_at")
            .eq("version_id", str(version_id))
            .eq("status", REQUIRED_REVIEWABLE_VERSION_STATUS)
            .order("created_at", desc=True)
            .limit(1)
            .execute()
        )
    except DB_CLIENT_ERRORS as exc:
        _translate_version_review_db_error(exc)

    rows = getattr(response, "data", None) or []
    if not rows:
        return None
    author_id = rows[0].get("author_id")
    return str(author_id) if author_id is not None else None


def record_library_version_review(
    client: Any,
    *,
    version_id: UUID | str,
    reviewer_id: UUID | str,
    decision: str,
    reason: str,
) -> dict[str, Any]:
    """Transiciona versión/solicitud y persiste el historial en una transacción."""
    try:
        response = client.rpc(
            "decide_library_version_review",
            {
                "p_version_id": str(version_id),
                "p_reviewer_id": str(reviewer_id),
                "p_decision": decision,
                "p_reason": reason,
            },
        ).execute()
    except DB_CLIENT_ERRORS as exc:
        _translate_version_review_db_error(exc)

    rows = getattr(response, "data", None) or []
    if not rows:
        raise LibraryVersionReviewPersistenceError(
            "La base de datos no devolvió la decisión de revisión creada."
        )
    review = dict(rows[0])
    review["review_id"] = review.pop("id")
    return review
