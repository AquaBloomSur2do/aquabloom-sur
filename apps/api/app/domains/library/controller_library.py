from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status

from apps.api.app.core.auth import verify_supabase_jwt
from apps.api.app.core.config import Settings, settings
from apps.api.app.core.database import supabase
from apps.api.app.core.dependencies import require_permission
from apps.api.app.domains.library.domain_library import (
    LIBRARY_READ_PERMISSION,
    LIBRARY_ROUTE_PREFIX,
)
from apps.api.app.domains.library.schemas_library import (
    LibraryResourceCreate,
    LibraryResourceCreated,
    LibraryResourceListItem,
    LibraryResourceVersionCreate,
    LibraryResourceVersionDetails,
    LibraryResourceVersionPublished,
    LibraryStartupStatus,
    ReviewDecisionInput,
)
from apps.api.app.domains.library.service_library import (
    collect_application_route_paths,
    create_library_resource_service,
    create_library_resource_version_service,
    decide_review_request_service,
    ensure_library_module_enabled,
    get_library_resource_version_service,
    get_library_startup_status,
    list_library_resource_versions_service,
    list_library_resources_service,
    publish_library_resource_version_service,
)

router = APIRouter(prefix=LIBRARY_ROUTE_PREFIX, tags=["Library"])


def get_library_settings() -> Settings:
    """Proveedor inyectable de configuración para aislar estado en pruebas."""
    return settings


def require_library_module_enabled(
    config: Annotated[Settings, Depends(get_library_settings)],
) -> None:
    """Guardia de ruta que exige el módulo de biblioteca habilitado."""
    ensure_library_module_enabled(config)


@router.get(
    "/status",
    response_model=LibraryStartupStatus,
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(require_library_module_enabled)],
    summary="Verificar estado de arranque y autorización del módulo de biblioteca",
)
def library_module_status(
    request: Request,
    config: Annotated[Settings, Depends(get_library_settings)],
    user: Annotated[
        dict[str, Any], Depends(require_permission(LIBRARY_READ_PERMISSION))
    ],
) -> LibraryStartupStatus:
    route_paths = collect_application_route_paths(request.app)
    return get_library_startup_status(
        user,
        registered_paths=route_paths,
        config=config,
    )


@router.get("/resources", response_model=list[LibraryResourceListItem])
def list_library_resources(
    organization_id: Annotated[UUID, Header(alias="X-Organization-ID")],
    payload: Annotated[dict, Depends(verify_supabase_jwt)],
):
    if supabase is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Servicio de base de datos no disponible.",
        )

    user_id = payload.get("sub")
    if not user_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token sin identificador de usuario.",
        )

    return list_library_resources_service(
        supabase, str(user_id), organization_id
    )


@router.post("/review-requests/{review_request_id}/decision")
def decide_review_request(
    review_request_id: UUID,
    decision_input: ReviewDecisionInput,
    payload: Annotated[dict, Depends(verify_supabase_jwt)],
):
    if supabase is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Servicio de base de datos no disponible.",
        )

    reviewer_id = payload.get("sub")
    if not reviewer_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token sin identificador de usuario.",
        )

    return decide_review_request_service(
        supabase, review_request_id, str(reviewer_id), decision_input
    )


@router.post(
    "/resources",
    response_model=LibraryResourceCreated,
    status_code=status.HTTP_201_CREATED,
)
def create_library_resource(
    resource_input: LibraryResourceCreate,
    organization_id: Annotated[UUID, Header(alias="X-Organization-ID")],
    payload: Annotated[dict, Depends(verify_supabase_jwt)],
):
    if supabase is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Servicio de base de datos no disponible.",
        )

    user_id = payload.get("sub")
    if not user_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token sin identificador de usuario.",
        )

    return create_library_resource_service(
        supabase, str(user_id), organization_id, resource_input
    )


@router.post(
    "/resources/{resource_id}/versions",
    response_model=LibraryResourceVersionDetails,
    status_code=status.HTTP_201_CREATED,
)
def create_library_resource_version(
    resource_id: UUID,
    version_input: LibraryResourceVersionCreate,
    organization_id: Annotated[UUID, Header(alias="X-Organization-ID")],
    payload: Annotated[dict, Depends(verify_supabase_jwt)],
):
    if supabase is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Servicio de base de datos no disponible.",
        )

    user_id = payload.get("sub")
    if not user_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token sin identificador de usuario.",
        )

    return create_library_resource_version_service(
        supabase,
        str(user_id),
        organization_id,
        resource_id,
        version_input,
    )


@router.get(
    "/resources/{resource_id}/versions",
    response_model=list[LibraryResourceVersionDetails],
)
def list_library_resource_versions(
    resource_id: UUID,
    organization_id: Annotated[UUID, Header(alias="X-Organization-ID")],
    payload: Annotated[dict, Depends(verify_supabase_jwt)],
):
    if supabase is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Servicio de base de datos no disponible.",
        )

    user_id = payload.get("sub")
    if not user_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token sin identificador de usuario.",
        )

    return list_library_resource_versions_service(
        supabase,
        str(user_id),
        organization_id,
        resource_id,
    )


@router.get(
    "/resources/{resource_id}/versions/{version_id}",
    response_model=LibraryResourceVersionDetails,
)
def get_library_resource_version(
    resource_id: UUID,
    version_id: UUID,
    organization_id: Annotated[UUID, Header(alias="X-Organization-ID")],
    payload: Annotated[dict, Depends(verify_supabase_jwt)],
):
    if supabase is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Servicio de base de datos no disponible.",
        )

    user_id = payload.get("sub")
    if not user_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token sin identificador de usuario.",
        )

    return get_library_resource_version_service(
        supabase,
        str(user_id),
        organization_id,
        resource_id,
        version_id,
    )


@router.post(
    "/versions/{version_id}/publish",
    response_model=LibraryResourceVersionPublished,
)
def publish_library_resource_version(
    version_id: UUID,
    organization_id: Annotated[UUID, Header(alias="X-Organization-ID")],
    payload: Annotated[dict, Depends(verify_supabase_jwt)],
):
    if supabase is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Servicio de base de datos no disponible.",
        )

    user_id = payload.get("sub")
    if not user_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token sin identificador de usuario.",
        )

    return publish_library_resource_version_service(
        supabase,
        str(user_id),
        organization_id,
        version_id,
    )
