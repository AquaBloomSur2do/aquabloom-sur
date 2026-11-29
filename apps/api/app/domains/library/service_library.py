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
    LibraryResourceListItem,
    LibraryResourceVersionCreate,
    LibraryResourceVersionDetails,
    LibraryResourceVersionPublished,
    ReviewDecisionInput,
)


def _validate_membership(
    client,
    user_id: UUID,
    organization_id: UUID,
    allowed_roles: set[str] | None = None,
) -> None:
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
    authorized = bool(memberships) and (
        allowed_roles is None
        or any(
            str(membership.get("role", "")).strip().lower() in allowed_roles
            for membership in memberships
        )
    )
    if not authorized:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                f"Se requiere una membresía activa con rol "
                f"{' u '.join(sorted(allowed_roles))}."
                if allowed_roles is not None
                else "Se requiere una membresía activa en la organización."
            ),
        )


def _parse_user_id(user_id: str) -> UUID:
    try:
        return UUID(user_id)
    except (ValueError, TypeError, AttributeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token sin un identificador de usuario válido.",
        ) from exc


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
    creator_id = _parse_user_id(user_id)
    _validate_membership(client, creator_id, organization_id, RESOURCE_CREATE_ROLES)
    _validate_membership(
        client, creator_id, organization_id, RESOURCE_CREATE_ROLES
    )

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


def create_library_resource_version_service(
    client,
    user_id: str,
    organization_id: UUID,
    resource_id: UUID,
    version_input: LibraryResourceVersionCreate,
) -> LibraryResourceVersionDetails:
    creator_id = _parse_user_id(user_id)
    _validate_membership(client, creator_id, organization_id, RESOURCE_CREATE_ROLES)
    _validate_membership(
        client, creator_id, organization_id, RESOURCE_CREATE_ROLES
    )

    params = {
        "p_resource_id": str(resource_id),
        "p_owner_organization_id": str(organization_id),
        "p_version": version_input.version,
        "p_author": version_input.author.model_dump(mode="json"),
        "p_license": (
            version_input.license.model_dump(mode="json")
            if version_input.license
            else None
        ),
        "p_source": version_input.source.model_dump(mode="json"),
    }

    try:
        response = client.rpc("create_library_resource_version", params).execute()
    except APIError as exc:
        if str(getattr(exc, "code", "")) == "23505":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="La versión indicada ya existe para este recurso.",
            ) from exc
        if str(getattr(exc, "code", "")) == "P0002":
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="No se encontró el recurso en la organización.",
            ) from exc
        raise

    if not isinstance(response.data, dict):
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="No se devolvieron los datos de la versión creada.",
        )

    try:
        return LibraryResourceVersionDetails.model_validate(response.data)
    except (TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="La base de datos devolvió una versión con formato inválido.",
        ) from exc


def get_library_resource_version_service(
    client,
    user_id: str,
    organization_id: UUID,
    resource_id: UUID,
    version_id: UUID,
) -> LibraryResourceVersionDetails:
    reader_id = _parse_user_id(user_id)
    _validate_membership(client, reader_id, organization_id)

    response = client.rpc(
        "get_library_resource_version",
        {
            "p_resource_id": str(resource_id),
            "p_version_id": str(version_id),
            "p_owner_organization_id": str(organization_id),
        },
    ).execute()
    if response.data is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No se encontró la versión del recurso en la organización.",
        )
    if not isinstance(response.data, dict):
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="La base de datos devolvió una versión con formato inválido.",
        )

    try:
        return LibraryResourceVersionDetails.model_validate(response.data)
    except (TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="La base de datos devolvió una versión con formato inválido.",
        ) from exc


def list_library_resource_versions_service(
    client,
    user_id: str,
    organization_id: UUID,
    resource_id: UUID,
) -> list[LibraryResourceVersionDetails]:
    reader_id = _parse_user_id(user_id)
    _validate_membership(client, reader_id, organization_id)

    response = client.rpc(
        "list_authorized_library_resource_versions",
        {
            "p_resource_id": str(resource_id),
            "p_owner_organization_id": str(organization_id),
        },
    ).execute()
    if response.data is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No se encontró el recurso en la organización.",
        )
    if not isinstance(response.data, list):
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="No se devolvió un listado válido de versiones.",
        )

    try:
        return [
            LibraryResourceVersionDetails.model_validate(version)
            for version in response.data
        ]
    except (TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="La base de datos devolvió una versión con formato inválido.",
        ) from exc


def list_library_resources_service(
    client,
    user_id: str,
    organization_id: UUID,
) -> list[LibraryResourceListItem]:
    reader_id = _parse_user_id(user_id)
    _validate_membership(client, reader_id, organization_id)

    response = client.rpc(
        "list_authorized_library_resources",
        {"p_owner_organization_id": str(organization_id)},
    ).execute()
    if not isinstance(response.data, list):
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="No se devolvió un listado válido de recursos.",
        )

    resources = []
    try:
        for resource in response.data:
            if not isinstance(resource, dict):
                raise TypeError("El recurso no es un objeto.")

            is_owned_by_organization = str(
                resource.get("owner_organization_id")
            ) == str(organization_id)
            version = resource.get("version")
            has_published_public_version = (
                resource.get("visibility") == "public"
                and isinstance(version, dict)
                and version.get("status") == "published"
            )
            if not is_owned_by_organization and not has_published_public_version:
                continue

            resources.append(LibraryResourceListItem.model_validate(resource))
    except (TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="La base de datos devolvió un recurso con formato inválido.",
        ) from exc

    return resources


def publish_library_resource_version_service(
    client,
    user_id: str,
    organization_id: UUID,
    version_id: UUID,
) -> LibraryResourceVersionPublished:
    publisher_id = _parse_user_id(user_id)
    _validate_membership(client, publisher_id, organization_id, {"org_admin"})

    try:
        response = client.rpc(
            "publish_library_version",
            {
                "p_version_id": str(version_id),
                "p_owner_organization_id": str(organization_id),
                "p_published_by": str(publisher_id),
            },
        ).execute()
    except APIError as exc:
        code = str(getattr(exc, "code", ""))
        if code == "P0002":
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="No se encontró la versión en la organización.",
            ) from exc
        if code == "P0001":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Solo se pueden publicar versiones en estado approved.",
            ) from exc
        raise

    if not isinstance(response.data, dict):
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="No se devolvieron los datos de la versión publicada.",
        )

    try:
        return LibraryResourceVersionPublished.model_validate(response.data)
    except (TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="La base de datos devolvió una publicación con formato inválido.",
        ) from exc
