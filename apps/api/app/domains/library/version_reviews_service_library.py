"""Coordinación de casos de uso para decisiones de revisión de biblioteca."""

from typing import Any
from uuid import UUID

from apps.api.app.domains.library.version_reviews_domain_library import (
    LibraryVersionNotFoundError,
    LibraryVersionReviewConflictError,
    ensure_reviewer_can_decide,
    ensure_version_is_submitted,
    normalize_review_reason,
    resolve_resulting_status,
)
from apps.api.app.domains.library.version_reviews_model_library import (
    find_active_membership,
    find_latest_submitted_request_author,
    find_parent_resource_for_version,
    find_version_for_review,
    record_library_version_review,
)


def decide_library_version_review_service(
    client: Any,
    *,
    version_id: UUID,
    reviewer_id: UUID,
    decision: str,
    reason: str,
) -> dict[str, Any]:
    """Autoriza, valida estado submitted y registra decisión de revisión."""
    cleaned_reason = normalize_review_reason(reason)
    resolve_resulting_status(decision)

    version = find_version_for_review(client, version_id)
    if version is None:
        raise LibraryVersionNotFoundError(
            "La versión de biblioteca solicitada no existe."
        )

    resource_id = version.get("resource_id")
    if not resource_id:
        raise LibraryVersionNotFoundError(
            "La versión de biblioteca solicitada no existe."
        )

    resource = find_parent_resource_for_version(client, str(resource_id))
    if resource is None:
        raise LibraryVersionNotFoundError(
            "La versión de biblioteca solicitada no existe."
        )

    owner_org_id = str(resource.get("owner_organization_id") or "")
    membership = find_active_membership(client, owner_org_id, reviewer_id)
    if membership is None:
        raise LibraryVersionNotFoundError(
            "La versión de biblioteca solicitada no existe."
        )

    ensure_version_is_submitted(version)

    request_author_id = find_latest_submitted_request_author(client, version_id)
    ensure_reviewer_can_decide(
        role=membership.get("role"),
        reviewer_id=str(reviewer_id),
        version=version,
        active_request_author_id=request_author_id,
    )
    if request_author_id is None:
        raise LibraryVersionReviewConflictError(
            "La versión no tiene una solicitud de revisión activa."
        )

    return record_library_version_review(
        client,
        version_id=version_id,
        reviewer_id=reviewer_id,
        decision=decision.strip(),
        reason=cleaned_reason,
    )
