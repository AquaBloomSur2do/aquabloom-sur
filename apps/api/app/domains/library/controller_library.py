from typing import Annotated, Any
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
)
from apps.api.app.domains.library.schemas_library import (
    LibraryFileUploadResponse,
    LibraryPublicationResponse,
    LibraryStartupStatus,
    ReviewDecisionInput,
)
from apps.api.app.domains.library.service_library import (
    collect_application_route_paths,
    decide_review_request_service,
    ensure_library_module_enabled,
    get_library_startup_status,
    publish_library_version_service,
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


# `GET` y `POST /resources` viven en `resources_controller_library.py` (PostgreSQL, AQU-493).
# Las rutas de versiones de recursos viven en `versions_controller_library.py` (PostgreSQL, AQU-494).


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
