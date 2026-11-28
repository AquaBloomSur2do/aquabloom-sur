from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status

from apps.api.app.core.auth import verify_supabase_jwt
from apps.api.app.core.database import supabase
from apps.api.app.domains.library.schemas_library import LibraryPublicationResponse
from apps.api.app.domains.library.service_library import (
    publish_library_version_service,
)

router = APIRouter(prefix="/api/v1/library", tags=["Library"])


def _require_database():
    if supabase is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Servicio de base de datos no disponible",
        )
    return supabase


@router.post(
    "/versions/{version_id}/publish",
    response_model=LibraryPublicationResponse,
)
def publish_library_version(
    version_id: UUID,
    payload: dict = Depends(verify_supabase_jwt),  # noqa: B008
):
    actor_id = payload.get("sub")
    try:
        parsed_actor_id = UUID(str(actor_id))
    except (ValueError, TypeError, AttributeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token sin un identificador de usuario válido.",
        ) from exc

    return publish_library_version_service(
        _require_database(), version_id, parsed_actor_id
    )
