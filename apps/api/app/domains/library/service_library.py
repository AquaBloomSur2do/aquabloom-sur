from datetime import UTC, datetime
from uuid import UUID

from fastapi import HTTPException, status
from postgrest.exceptions import APIError

from apps.api.app.domains.library.domain_library import (
    RESOURCE_CREATE_ROLES,
    REVIEW_ROLES,
    SelfReviewForbiddenError,
    ensure_not_self_review,
)
from apps.api.app.domains.library.schemas_library import (
    LibraryResourceCreate,
    LibraryResourceCreated,
    ReviewDecisionInput,
)


def _validate_creator_membership(client, user_id: UUID, organization_id: UUID) -> None:
    response = (
        client.table("memberships")
        .select("role")
        .eq("user_id", str(user_id))
        .eq("organization_id", str(organization_id))
        .eq("status", "active")
        .limit(1)
        .execute()
    )
    memberships = response.data or []
    if not any(
        str(membership.get("role", "")).strip().lower() in RESOURCE_CREATE_ROLES
        for membership in memberships
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Se requiere una membresía activa con rol author u org_admin.",
        )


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


def create_library_resource_service(
    client,
    user_id: str,
    organization_id: UUID,
    resource_input: LibraryResourceCreate,
) -> LibraryResourceCreated:
    try:
        creator_id = UUID(user_id)
    except (ValueError, TypeError, AttributeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token sin un identificador de usuario válido.",
        ) from exc

    _validate_creator_membership(client, creator_id, organization_id)

    params = {
        "p_owner_organization_id": str(organization_id),
        "p_title": resource_input.title,
        "p_resource_type": resource_input.resource_type,
        "p_lake_id": str(resource_input.lake_id) if resource_input.lake_id else None,
        "p_visibility": resource_input.visibility,
        "p_version": resource_input.version,
        "p_author": resource_input.author.model_dump(mode="json"),
        "p_license": (
            resource_input.license.model_dump(mode="json")
            if resource_input.license
            else None
        ),
        "p_source": resource_input.source.model_dump(mode="json"),
    }

    try:
        response = client.rpc(
            "create_library_resource_with_initial_version", params
        ).execute()
    except APIError as exc:
        if str(getattr(exc, "code", "")) == "23505":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Ya existe un recurso con ese título en la organización.",
            ) from exc
        raise

    result = response.data
    if not isinstance(result, dict):
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="No se devolvieron los datos del recurso creado.",
        )

    try:
        return LibraryResourceCreated.model_validate(
            {
                **result["resource"],
                "initial_version": result["version"],
            }
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="La base de datos devolvió un recurso con formato inválido.",
        ) from exc
