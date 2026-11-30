"""Reglas puras de dominio para solicitudes de revisión de versiones de biblioteca."""

from typing import Any

INITIAL_REVIEW_REQUEST_STATUS = "submitted"
REQUIRED_SUBMITTABLE_VERSION_STATUS = "draft"

ALLOWED_REVIEW_REQUEST_CREATOR_ROLES = frozenset({"author", "org_admin"})
ALLOWED_REVIEW_REQUEST_READER_ROLES = frozenset({"author", "reviewer", "org_admin"})


class LibraryReviewDomainError(Exception):
    """Error base del flujo de solicitudes de revisión de biblioteca."""


class LibraryReviewVersionNotFoundError(LibraryReviewDomainError):
    """La versión o recurso de biblioteca no existe o no es visible al usuario."""


class LibraryReviewAccessDeniedError(LibraryReviewDomainError):
    """El miembro de la organización no tiene rol autorizado para la operación."""


class LibraryReviewStateConflictError(LibraryReviewDomainError):
    """El estado actual de la versión no admite envío a revisión."""


class LibraryReviewDuplicateConflictError(LibraryReviewDomainError):
    """Ya existe una solicitud de revisión activa en estado submitted."""


class LibraryReviewValidationError(LibraryReviewDomainError, ValueError):
    """Los datos de la solicitud incumplen las restricciones de integridad."""


class LibraryReviewPersistenceError(LibraryReviewDomainError):
    """Error inesperado al consultar o persistir solicitudes de revisión."""


def can_submit_library_review_request(role: str | None) -> bool:
    """Verifica si el rol organizacional puede enviar una versión a revisión."""
    if not role:
        return False
    return role.strip().lower() in ALLOWED_REVIEW_REQUEST_CREATOR_ROLES


def can_read_library_review_requests(role: str | None) -> bool:
    """Verifica si el rol organizacional puede consultar solicitudes de revisión."""
    if not role:
        return False
    return role.strip().lower() in ALLOWED_REVIEW_REQUEST_READER_ROLES


def normalize_review_notes(notes: str | None) -> str | None:
    """Recorta espacios extremos de notes y convierte cadenas vacías en None."""
    if notes is None:
        return None
    cleaned = notes.strip()
    return cleaned if cleaned else None


def ensure_version_can_be_submitted(version: dict[str, Any]) -> None:
    """Exige que la versión esté en estado draft y sin metadatos faltantes."""
    current_status = str(version.get("status") or "").strip().lower()
    if current_status != REQUIRED_SUBMITTABLE_VERSION_STATUS:
        raise LibraryReviewStateConflictError(
            "Solo una versión en estado 'draft' puede enviarse a revisión."
        )

    if "author" in version and not isinstance(version.get("author"), dict):
        raise LibraryReviewStateConflictError(
            "La versión debe contar con atribución de autor válida antes de enviarse."
        )

    if "source" in version:
        source = version.get("source")
        if not isinstance(source, dict) or not str(source.get("name") or "").strip():
            raise LibraryReviewStateConflictError(
                "La versión debe contar con fuente válida antes de enviarse."
            )
