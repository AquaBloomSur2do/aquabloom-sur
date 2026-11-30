"""Reglas puras de dominio para decisiones de revisión de versiones de biblioteca."""

from typing import Any

REQUIRED_REVIEWABLE_VERSION_STATUS = "submitted"
ALLOWED_REVIEW_DECISION_ROLES = frozenset({"reviewer", "org_admin"})


class LibraryVersionReviewDomainError(Exception):
    """Error base del dominio de decisiones de revisión de biblioteca."""


class LibraryVersionNotFoundError(LibraryVersionReviewDomainError):
    """La versión o recurso no existe o no es accesible para el usuario."""


class LibraryVersionReviewForbiddenError(LibraryVersionReviewDomainError):
    """El usuario carece de rol autorizado o intenta auto-revisar su versión."""


class LibraryVersionReviewConflictError(LibraryVersionReviewDomainError):
    """La versión no se encuentra en estado submitted o ya cambió concurrentemente."""


class LibraryVersionReviewValidationError(LibraryVersionReviewDomainError, ValueError):
    """Los datos de la decisión incumplen las reglas del dominio."""


class LibraryVersionReviewPersistenceError(LibraryVersionReviewDomainError):
    """Error de persistencia o consulta en la base de datos."""


def normalize_review_reason(reason: str) -> str:
    """Recorta espacios en los extremos de reason y exige contenido no vacío."""
    cleaned = reason.strip()
    if not cleaned:
        raise LibraryVersionReviewValidationError(
            "El motivo de la revisión no puede estar vacío."
        )
    if len(cleaned) > 1000:
        raise LibraryVersionReviewValidationError(
            "El motivo de la revisión no puede superar 1000 caracteres."
        )
    return cleaned


def resolve_resulting_status(decision: str) -> str:
    """Determina el estado resultante de la versión según la decisión de revisión."""
    normalized = decision.strip()
    if normalized == "approved":
        return "approved"
    if normalized == "changes_requested":
        return "draft"
    raise LibraryVersionReviewValidationError(
        "Decisión de revisión inválida: debe ser 'approved' o 'changes_requested'."
    )


def ensure_reviewer_can_decide(
    *,
    role: str | None,
    reviewer_id: str,
    version: dict[str, Any],
    active_request_author_id: str | None = None,
) -> None:
    """Valida rol autorizado y regla anti-auto-revisión (S3-29), incluso para org_admin."""
    normalized_role = (role or "").strip().lower()
    if normalized_role not in ALLOWED_REVIEW_DECISION_ROLES:
        raise LibraryVersionReviewForbiddenError(
            "No tienes rol de revisor o administrador para decidir esta versión."
        )

    author_candidates = {
        str(version.get(field)).strip()
        for field in ("created_by", "author_id", "submitted_by")
        if version.get(field) is not None and str(version.get(field)).strip()
    }
    if active_request_author_id and str(active_request_author_id).strip():
        author_candidates.add(str(active_request_author_id).strip())

    if str(reviewer_id).strip() in author_candidates:
        raise LibraryVersionReviewForbiddenError(
            "No puedes revisar ni aprobar tu propia versión enviada a revisión."
        )


def ensure_version_is_submitted(version: dict[str, Any]) -> None:
    """Exige que la versión objetivo esté exactamente en estado submitted."""
    current_status = str(version.get("status") or "").strip().lower()
    if current_status != REQUIRED_REVIEWABLE_VERSION_STATUS:
        raise LibraryVersionReviewConflictError(
            "Solo se pueden decidir versiones en estado 'submitted'."
        )
