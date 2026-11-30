from typing import Annotated, Any, NoReturn
from uuid import UUID

from fastapi import (
    APIRouter,
    Depends,
    File,
    Header,
    HTTPException,
    Request,
    UploadFile,
    status,
)

from apps.api.app.core.auth import verify_supabase_jwt
from apps.api.app.core.config import Settings, settings
from apps.api.app.core.database import supabase
from apps.api.app.core.dependencies import require_permission
from apps.api.app.domains.library import domain_library
from apps.api.app.domains.library.domain_library import (
    LIBRARY_READ_PERMISSION,
    LIBRARY_ROUTE_PREFIX,
    LibraryAccessDeniedError,
    LibraryDomainError,
    LibraryIntegrityError,
    LibraryResourceNotFoundError,
    LibraryVersionConflictError,
    LibraryVersionNotFoundError,
)
from apps.api.app.domains.library.schemas_library import (
    LibraryFileUploadResponse,
    LibraryPublicationResponse,
    LibraryResourceCreate,
    LibraryResourceCreated,
    LibraryResourceListItem,
    LibraryResourceVersionCreate,
    LibraryResourceVersionDetails,
    LibraryResourceVersionUpdate,
    LibraryStartupStatus,
    LibraryVersionCreate,
    LibraryVersionResponse,
    ReviewDecisionInput,
)
from apps.api.app.domains.library.service_library import (
    collect_application_route_paths,
    create_library_resource_service,
    create_library_resource_version_service,
    create_library_version_service,
    decide_review_request_service,
    ensure_library_module_enabled,
    get_library_resource_version_service,
    get_library_startup_status,
    get_library_version_service,
    list_library_resource_versions_service,
    list_library_resources_service,
    publish_library_version_service,
    update_library_resource_version_service,
    upload_library_file_service,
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


def _require_database():
    if supabase is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Servicio de base de datos no disponible.",
        )
    return supabase


def _extract_user_id(payload: dict) -> UUID:
    sub = payload.get("sub")
    if not isinstance(sub, str) or not sub.strip():
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="El token no contiene un identificador de usuario válido.",
        )
    try:
        return UUID(sub.strip())
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Identificador de usuario inválido en el token.",
        ) from exc


@router.post(
    "/files",
    response_model=LibraryFileUploadResponse,
    status_code=status.HTTP_201_CREATED,
)
def upload_library_file(
    file: Annotated[UploadFile, File(...)],
    current_user: Annotated[dict, Depends(verify_supabase_jwt)],
) -> LibraryFileUploadResponse:
    """Carga un archivo a la biblioteca previa validación de tipo y tamaño."""
    client = _require_database()
    actor_id = str(_extract_user_id(current_user))
    content = file.file.read(domain_library.MAX_LIBRARY_FILE_BYTES + 1)
    return upload_library_file_service(
        client,
        raw_filename=file.filename,
        content_type=file.content_type,
        content=content,
        uploaded_by=actor_id,
    )


def _raise_http_from_domain_error(exc: LibraryDomainError) -> NoReturn:
    if isinstance(exc, LibraryAccessDeniedError):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc
    if isinstance(exc, (LibraryResourceNotFoundError, LibraryVersionNotFoundError)):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    if isinstance(exc, LibraryVersionConflictError):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    if isinstance(exc, LibraryIntegrityError):
        raise HTTPException(
            status_code=getattr(status, "HTTP_422_UNPROCESSABLE_CONTENT", 422),
            detail=str(exc),
        ) from exc
    raise HTTPException(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        detail=str(exc),
    ) from exc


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
    client = _require_database()
    user_id = _extract_user_id(payload)
    return list_library_resources_service(client, str(user_id), organization_id)


@router.post(
    "/versions",
    response_model=LibraryVersionResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_library_version(
    payload: LibraryVersionCreate,
    token_payload: Annotated[dict, Depends(verify_supabase_jwt)],
):
    """Crea una version de recurso de biblioteca con licencia y procedencia."""
    client = _require_database()
    user_id = _extract_user_id(token_payload)
    try:
        return create_library_version_service(client, payload, user_id)
    except LibraryDomainError as exc:
        _raise_http_from_domain_error(exc)


@router.get(
    "/versions/{version_id}",
    response_model=LibraryVersionResponse,
    status_code=status.HTTP_200_OK,
)
def get_library_version(
    version_id: UUID,
    token_payload: Annotated[dict, Depends(verify_supabase_jwt)],
):
    """Consulta una version de biblioteca conservando su licencia y procedencia."""
    client = _require_database()
    user_id = _extract_user_id(token_payload)
    try:
        return get_library_version_service(client, version_id, user_id)
    except LibraryDomainError as exc:
        _raise_http_from_domain_error(exc)


@router.post("/review-requests/{review_request_id}/decision")
def decide_review_request(
    review_request_id: UUID,
    decision_input: ReviewDecisionInput,
    payload: Annotated[dict, Depends(verify_supabase_jwt)],
):
    client = _require_database()
    reviewer_id = _extract_user_id(payload)
    return decide_review_request_service(
        client, review_request_id, str(reviewer_id), decision_input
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
    client = _require_database()
    user_id = _extract_user_id(payload)
    return create_library_resource_service(
        client, str(user_id), organization_id, resource_input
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
    client = _require_database()
    user_id = _extract_user_id(payload)
    return create_library_resource_version_service(
        client,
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
    client = _require_database()
    user_id = _extract_user_id(payload)
    return list_library_resource_versions_service(
        client,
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
    client = _require_database()
    user_id = _extract_user_id(payload)
    return get_library_resource_version_service(
        client,
        str(user_id),
        organization_id,
        resource_id,
        version_id,
    )


@router.post(
    "/versions/{version_id}/publish",
    response_model=LibraryPublicationResponse,
)
def publish_library_version(
    version_id: UUID,
    payload: Annotated[dict, Depends(verify_supabase_jwt)],
    x_organization_id: Annotated[
        UUID | None, Header(alias="X-Organization-ID")
    ] = None,
) -> LibraryPublicationResponse:
    user_id = _extract_user_id(payload)
    client = _require_database()
    return publish_library_version_service(
        client,
        version_id,
        user_id,
        organization_id=x_organization_id,
    )


@router.patch(
    "/versions/{version_id}",
    response_model=LibraryResourceVersionDetails,
)
def update_library_resource_version(
    version_id: UUID,
    version_update: LibraryResourceVersionUpdate,
    organization_id: Annotated[UUID, Header(alias="X-Organization-ID")],
    payload: Annotated[dict, Depends(verify_supabase_jwt)],
):
    client = _require_database()
    user_id = _extract_user_id(payload)
    return update_library_resource_version_service(
        client,
        str(user_id),
        organization_id,
        version_id,
        version_update,
    )
