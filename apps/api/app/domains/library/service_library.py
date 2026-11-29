import logging
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from fastapi import HTTPException, status
from postgrest.exceptions import APIError

from apps.api.app.core.config import Settings
from apps.api.app.domains.library.domain_library import (
    LIBRARY_AUTH_PROVIDER,
    LIBRARY_MODULE_NAME,
    LIBRARY_READ_PERMISSION,
    LIBRARY_ROUTE_PREFIX,
    LIBRARY_STATUS_ROUTE,
    RESOURCE_CREATE_ROLES,
    REVIEW_ROLES,
    SelfReviewForbiddenError,
    ensure_not_self_review,
    extract_authenticated_subject,
    is_library_route_registered,
)
from apps.api.app.domains.library.model_library import (
    get_library_environment_snapshot,
)
from apps.api.app.domains.library.schemas_library import (
    LibraryAuthorizationInfo,
    LibraryResourceCreate,
    LibraryResourceCreated,
    LibraryStartupStatus,
    ReviewDecisionInput,
)

logger = logging.getLogger(__name__)


def collect_application_route_paths(
    container: Any,
    *,
    prefix: str = "",
) -> list[str]:
    """Recopila rutas registradas en apps, routers incluidos y montajes."""
    collected: list[str] = []
    for route in getattr(container, "routes", ()):
        original_router = getattr(route, "original_router", None)
        if original_router is not None:
            include_context = getattr(route, "include_context", None)
            nested_prefix = getattr(include_context, "prefix", "") or ""
            collected.extend(
                collect_application_route_paths(
                    original_router,
                    prefix=f"{prefix}{nested_prefix}",
                )
            )
            continue

        route_path = getattr(route, "path", None)
        nested_routes = getattr(route, "routes", None)
        if nested_routes is not None:
            nested_prefix = (
                f"{prefix}{route_path}"
                if isinstance(route_path, str)
                else prefix
            )
            collected.extend(
                collect_application_route_paths(route, prefix=nested_prefix)
            )
            continue

        if isinstance(route_path, str):
            collected.append(f"{prefix}{route_path}")
    return collected


def ensure_library_module_enabled(config: Settings | None = None) -> None:
    """Rechaza el acceso cuando el módulo de biblioteca está deshabilitado."""
    snapshot = get_library_environment_snapshot(config)
    if not snapshot.enabled:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="El módulo de biblioteca no está habilitado.",
        )


def get_library_startup_status(
    user_payload: dict[str, Any] | None = None,
    *,
    registered_paths: Iterable[str] | None = None,
    config: Settings | None = None,
) -> LibraryStartupStatus:
    """Construye el reporte de estado y autorización del módulo de biblioteca."""
    snapshot = get_library_environment_snapshot(config)
    routes = (
        sorted(
            {
                path
                for path in registered_paths
                if isinstance(path, str)
                and path.startswith(LIBRARY_ROUTE_PREFIX)
            }
        )
        if registered_paths is not None
        else [LIBRARY_STATUS_ROUTE]
    )
    return LibraryStartupStatus(
        module=LIBRARY_MODULE_NAME,
        status="ready" if snapshot.enabled else "disabled",
        enabled=snapshot.enabled,
        environment=snapshot.environment,
        authorization=LibraryAuthorizationInfo(
            provider=LIBRARY_AUTH_PROVIDER,
            required_permission=LIBRARY_READ_PERMISSION,
            authenticated_subject=extract_authenticated_subject(user_payload),
        ),
        routes=routes,
    )


def verify_library_module_startup(
    application: Any,
    *,
    config: Settings | None = None,
) -> LibraryStartupStatus:
    """Verifica que el módulo de biblioteca quedó registrado en Core."""
    route_paths = collect_application_route_paths(application)
    if not is_library_route_registered(route_paths):
        raise RuntimeError(
            f"El módulo '{LIBRARY_MODULE_NAME}' no registró la ruta "
            f"'{LIBRARY_STATUS_ROUTE}'."
        )

    startup_status = get_library_startup_status(
        registered_paths=route_paths,
        config=config,
    )
    logger.info(
        "Arranque del módulo de biblioteca verificado | "
        "enabled=%s | status=%s | env=%s",
        startup_status.enabled,
        startup_status.status,
        startup_status.environment,
    )
    return startup_status


def _validate_creator_membership(
    client,
    user_id: UUID,
    organization_id: UUID,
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
        "p_lake_id": (
            str(resource_input.lake_id) if resource_input.lake_id else None
        ),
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
