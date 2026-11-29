from typing import Annotated, Any

from fastapi import APIRouter, Depends, FastAPI, Request, status

from apps.api.app.core.config import Settings, settings
from apps.api.app.core.dependencies import require_permission
from apps.api.app.domains.library.domain_library import (
    LIBRARY_READ_PERMISSION,
    LIBRARY_ROUTE_PREFIX,
)
from apps.api.app.domains.library.schemas_library import LibraryStartupStatus
from apps.api.app.domains.library.service_library import (
    collect_application_route_paths,
    ensure_library_module_enabled,
    get_library_startup_status,
    verify_library_module_startup,
)


def get_library_settings() -> Settings:
    """Proveedor inyectable de configuración para aislar estado en pruebas."""
    return settings


def require_library_module_enabled(
    config: Annotated[Settings, Depends(get_library_settings)],
) -> None:
    """Guardia de ruta que exige el módulo de biblioteca habilitado."""
    ensure_library_module_enabled(config)


router = APIRouter(
    prefix=LIBRARY_ROUTE_PREFIX,
    tags=["Library"],
    dependencies=[Depends(require_library_module_enabled)],
)


@router.get(
    "/status",
    response_model=LibraryStartupStatus,
    status_code=status.HTTP_200_OK,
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


def register_library_module(
    application: FastAPI,
    *,
    responses: dict[int | str, dict[str, Any]] | None = None,
    config: Settings | None = None,
) -> LibraryStartupStatus:
    """Monta el router del módulo en Core y verifica su registro de arranque."""
    application.include_router(router, responses=responses)
    return verify_library_module_startup(application, config=config)
