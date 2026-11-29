from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, status

from apps.api.app.core.auth import verify_supabase_jwt
from apps.api.app.core.database import supabase
from apps.api.app.domains.library.schemas_library import (
    LibraryResourceCreate,
    LibraryResourceCreated,
)
from apps.api.app.domains.library.service_library import (
    create_library_resource_service,
)

router = APIRouter(prefix="/api/v1/library", tags=["Library"])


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
