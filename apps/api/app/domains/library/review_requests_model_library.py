"""Acceso a datos en el esquema library para solicitudes de revisión."""

from typing import Any, NoReturn
from uuid import UUID

from apps.api.app.domains.library.review_requests_domain_library import (
    INITIAL_REVIEW_REQUEST_STATUS,
    REQUIRED_SUBMITTABLE_VERSION_STATUS,
    LibraryReviewDuplicateConflictError,
    LibraryReviewPersistenceError,
    LibraryReviewValidationError,
    LibraryReviewVersionNotFoundError,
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

REVIEW_REQUEST_COLUMNS = "id, version_id, author_id, status, notes, created_at"


def _translate_library_review_db_error(exc: Exception) -> NoReturn:
    """Traduce errores de PostgREST/PostgreSQL a excepciones del dominio."""
    error_code = str(getattr(exc, "code", ""))
    if error_code == "23505":
        raise LibraryReviewDuplicateConflictError(
            "Ya existe una solicitud de revisión activa para esta versión."
        ) from exc
    if error_code in {"23503", "PGRST116"}:
        raise LibraryReviewVersionNotFoundError(
            "La versión de biblioteca solicitada no existe."
        ) from exc
    if error_code == "23514":
        raise LibraryReviewValidationError(
            "La solicitud incumple las restricciones de integridad en base de datos."
        ) from exc
    raise LibraryReviewPersistenceError(
        "No se pudo completar la operación de revisión en el dominio library."
    ) from exc


def find_library_resource_version_by_id(
    client: Any,
    version_id: UUID | str,
) -> dict[str, Any] | None:
    """Consulta una versión concreta en library.resource_versions."""
    try:
        response = (
            client.schema("library")
            .table("resource_versions")
            .select("id, resource_id, version, status, author, license, source")
            .eq("id", str(version_id))
            .limit(1)
            .execute()
        )
    except DB_CLIENT_ERRORS as exc:
        _translate_library_review_db_error(exc)

    rows = getattr(response, "data", None) or []
    return dict(rows[0]) if rows else None


def find_library_resource_by_id(
    client: Any,
    resource_id: UUID | str,
) -> dict[str, Any] | None:
    """Consulta el recurso padre en library.resources para resolver organización."""
    try:
        response = (
            client.schema("library")
            .table("resources")
            .select("id, owner_organization_id, visibility")
            .eq("id", str(resource_id))
            .limit(1)
            .execute()
        )
    except DB_CLIENT_ERRORS as exc:
        _translate_library_review_db_error(exc)

    rows = getattr(response, "data", None) or []
    return dict(rows[0]) if rows else None


def find_active_organization_membership(
    client: Any,
    organization_id: str,
    user_id: UUID | str,
) -> dict[str, Any] | None:
    """Verifica la membresía activa del usuario en la organización propietaria."""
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
        _translate_library_review_db_error(exc)

    rows = getattr(response, "data", None) or []
    return dict(rows[0]) if rows else None


def has_active_review_request_for_version(
    client: Any,
    version_id: UUID | str,
) -> bool:
    """Comprueba si ya existe una solicitud en estado submitted para la versión."""
    try:
        response = (
            client.schema("library")
            .table("resource_review_requests")
            .select("id")
            .eq("version_id", str(version_id))
            .eq("status", INITIAL_REVIEW_REQUEST_STATUS)
            .limit(1)
            .execute()
        )
    except DB_CLIENT_ERRORS as exc:
        _translate_library_review_db_error(exc)

    rows = getattr(response, "data", None) or []
    return len(rows) > 0


def insert_library_review_request(
    client: Any,
    *,
    version_id: UUID | str,
    author_id: UUID | str,
    notes: str | None = None,
) -> dict[str, Any]:
    """Inserta una solicitud en library.resource_review_requests como submitted."""
    payload: dict[str, Any] = {
        "version_id": str(version_id),
        "author_id": str(author_id),
        "status": INITIAL_REVIEW_REQUEST_STATUS,
        "notes": notes,
    }
    try:
        response = (
            client.schema("library")
            .table("resource_review_requests")
            .insert(payload)
            .execute()
        )
    except DB_CLIENT_ERRORS as exc:
        _translate_library_review_db_error(exc)

    rows = getattr(response, "data", None) or []
    if not rows:
        raise LibraryReviewPersistenceError(
            "La base de datos no devolvió la solicitud de revisión creada."
        )
    return dict(rows[0])


def transition_library_version_to_submitted(
    client: Any,
    version_id: UUID | str,
) -> dict[str, Any] | None:
    """Actualiza atómicamente la versión desde draft hacia submitted."""
    try:
        response = (
            client.schema("library")
            .table("resource_versions")
            .update({"status": INITIAL_REVIEW_REQUEST_STATUS})
            .eq("id", str(version_id))
            .eq("status", REQUIRED_SUBMITTABLE_VERSION_STATUS)
            .execute()
        )
    except DB_CLIENT_ERRORS as exc:
        _translate_library_review_db_error(exc)

    rows = getattr(response, "data", None) or []
    return dict(rows[0]) if rows else None


def delete_library_review_request_by_id(
    client: Any,
    request_id: UUID | str,
) -> None:
    """Elimina una solicitud recién insertada si falla la transición de estado."""
    try:
        (
            client.schema("library")
            .table("resource_review_requests")
            .delete()
            .eq("id", str(request_id))
            .execute()
        )
    except DB_CLIENT_ERRORS as exc:
        _translate_library_review_db_error(exc)


def list_library_review_requests_by_version(
    client: Any,
    version_id: UUID | str,
) -> list[dict[str, Any]]:
    """Lista solicitudes de revisión de una versión ordenadas por created_at DESC."""
    try:
        response = (
            client.schema("library")
            .table("resource_review_requests")
            .select(REVIEW_REQUEST_COLUMNS)
            .eq("version_id", str(version_id))
            .order("created_at", desc=True)
            .execute()
        )
    except DB_CLIENT_ERRORS as exc:
        _translate_library_review_db_error(exc)

    rows = getattr(response, "data", None) or []
    return [dict(row) for row in rows]
