from fastapi import APIRouter, Depends

from apps.api.app.core.auth import get_current_user
from apps.api.app.domains.identity import service_organizations
from apps.api.app.domains.identity.schemas_identity import UserOrganizationResponse

router = APIRouter(prefix="/api/v1/organizations", tags=["Organizations"])


@router.get("/", response_model=list[UserOrganizationResponse])
def get_user_organizations(current_user: dict = Depends(get_current_user)):  # noqa: B008
    """Recupera las organizaciones exclusivas del usuario autenticado."""
    return service_organizations.list_user_organizations(current_user["id"])
