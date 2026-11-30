"""Orquestación de casos de uso para solicitudes de revisión de biblioteca."""

import logging
from typing import Any
from uuid import UUID

from apps.api.app.domains.library.review_requests_domain_library import (
    LibraryReviewAccessDeniedError,
    LibraryReviewDomainError,
    LibraryReviewDuplicateConflictError,
    LibraryReviewStateConflictError,
    LibraryReviewVersionNotFoundError,
    can_read_library_review_requests,
    can_submit_library_review_request,
    ensure_version_can_be_submitted,
    normalize_review_notes,
)
from apps.api.app.domains.library.review_requests_model_library import (
    delete_library_review_request_by_id,
    find_active_organization_membership,
    find_library_resource_by_id,
    find_library_resource_version_by_id,
    has_active_review_request_for_version,
    insert_library_review_request,
    list_library_review_requests_by_version,
    transition_library_version_to_submitted,
)

logger = logging.getLogger(__name__)


def _authorize_version_membership(
    client: Any,
    *,
    version_id: UUID,
    user_id: UUID,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Resuelve versión, recurso padre y membresía activa ocultando IDs ajenos."""
    version = find_library_resource_version_by_id(client, version_id)
    if version is None:
        raise LibraryReviewVersionNotFoundError(
            "La versión de biblioteca solicitada no existe."
        )

    resource_id = version.get("resource_id")
    if not resource_id:
        raise LibraryReviewVersionNotFoundError(
            "La versión de biblioteca solicitada no existe."
        )

    resource = find_library_resource_by_id(client, str(resource_id))
    if resource is None:
        raise LibraryReviewVersionNotFoundError(
            "La versión de biblioteca solicitada no existe."
        )

    owner_org_id = str(resource.get("owner_organization_id") or "")
    membership = find_active_organization_membership(client, owner_org_id, user_id)
    if membership is None:
        raise LibraryReviewVersionNotFoundError(
            "La versión de biblioteca solicitada no existe."
        )

    return version, membership


def create_library_review_request_service(
    client: Any,
    *,
    version_id: UUID,
    author_id: UUID,
    notes: str | None = None,
) -> dict[str, Any]:
    """Valida organización, rol y estado draft, registra solicitud y pasa a submitted."""
    version, membership = _authorize_version_membership(
        client,
        version_id=version_id,
        user_id=author_id,
    )

    if not can_submit_library_review_request(membership.get("role")):
        raise LibraryReviewAccessDeniedError(
            "No tienes permisos para enviar esta versión de biblioteca a revisión."
        )

    ensure_version_can_be_submitted(version)

    if has_active_review_request_for_version(client, version_id):
        raise LibraryReviewDuplicateConflictError(
            "Ya existe una solicitud de revisión activa para esta versión."
        )

    cleaned_notes = normalize_review_notes(notes)
    created = insert_library_review_request(
        client,
        version_id=version_id,
        author_id=author_id,
        notes=cleaned_notes,
    )

    try:
        updated_version = transition_library_version_to_submitted(client, version_id)
    except LibraryReviewDomainError:
        try:
            delete_library_review_request_by_id(client, created["id"])
        except LibraryReviewDomainError:
            logger.warning(
                "No se pudo compensar la solicitud tras fallo al actualizar versión.",
                extra={"review_request_id": created.get("id")},
            )
        raise

    if updated_version is None:
        try:
            delete_library_review_request_by_id(client, created["id"])
        except LibraryReviewDomainError:
            logger.warning(
                "No se pudo compensar solicitud ante transición concurrente.",
                extra={"review_request_id": created.get("id")},
            )
        raise LibraryReviewStateConflictError(
            "La versión ya no se encuentra en estado 'draft' para enviarse a revisión."
        )

    return created


def list_library_review_requests_service(
    client: Any,
    *,
    version_id: UUID,
    requester_id: UUID,
) -> list[dict[str, Any]]:
    """Lista las solicitudes de revisión de una versión verificando acceso."""
    _version, membership = _authorize_version_membership(
        client,
        version_id=version_id,
        user_id=requester_id,
    )

    if not can_read_library_review_requests(membership.get("role")):
        raise LibraryReviewAccessDeniedError(
            "No tienes permisos para consultar las solicitudes de revisión."
        )

    return list_library_review_requests_by_version(client, version_id)
