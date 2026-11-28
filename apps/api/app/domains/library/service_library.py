from datetime import UTC, datetime
from uuid import UUID

from fastapi import HTTPException, status

from apps.api.app.domains.library.domain_library import (
    REVIEW_ROLES,
    SelfReviewForbiddenError,
    ensure_not_self_review,
)
from apps.api.app.domains.library.schemas_library import ReviewDecisionInput


def _fetch_rows(query) -> list[dict]:
    response = query.execute()
    return response.data or []


def decide_review_request_service(
    client,
    review_request_id: UUID,
    reviewer_id: str,
    decision_input: ReviewDecisionInput,
) -> dict:
    try:
        reviewer_id = str(UUID(reviewer_id))
    except (ValueError, TypeError, AttributeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token sin un identificador de usuario válido.",
        ) from exc

    library_client = client.schema("library")
    requests = _fetch_rows(
        library_client.table("review_requests")
        .select("id, resource_version_id, organization_id, author_id, status")
        .eq("id", str(review_request_id))
        .limit(1)
    )
    if not requests:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="La solicitud de revisión no existe.",
        )

    review_request = requests[0]
    try:
        author_id = str(UUID(str(review_request["author_id"])))
    except (KeyError, ValueError, TypeError, AttributeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="La solicitud de revisión no tiene un autor válido.",
        ) from exc

    try:
        ensure_not_self_review(reviewer_id, author_id)
    except SelfReviewForbiddenError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
            headers={"X-Error-Code": "SELF_REVIEW_FORBIDDEN"},
        ) from exc

    if review_request.get("status") != "submitted":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="La solicitud ya no está pendiente de revisión.",
            headers={"X-Error-Code": "REVIEW_REQUEST_NOT_PENDING"},
        )

    memberships = _fetch_rows(
        client.table("memberships")
        .select("role")
        .eq("user_id", reviewer_id)
        .eq("organization_id", str(review_request["organization_id"]))
        .eq("status", "active")
    )
    if not any(
        str(membership.get("role", "")).strip().lower() in REVIEW_ROLES
        for membership in memberships
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No tienes permisos para revisar esta solicitud.",
        )

    decided_at = datetime.now(UTC).isoformat()
    updated = _fetch_rows(
        library_client.table("review_requests")
        .update(
            {
                "status": decision_input.decision,
                "decision": decision_input.decision,
                "reason": decision_input.reason,
                "decided_by": reviewer_id,
                "decided_at": decided_at,
            }
        )
        .eq("id", str(review_request_id))
        .eq("status", "submitted")
        .neq("author_id", reviewer_id)
    )
    if not updated:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="La solicitud cambió mientras se registraba la decisión.",
            headers={"X-Error-Code": "REVIEW_REQUEST_NOT_PENDING"},
        )
    return updated[0]
