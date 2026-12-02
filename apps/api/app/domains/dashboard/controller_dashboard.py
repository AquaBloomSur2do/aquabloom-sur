from typing import Annotated

from fastapi import APIRouter, Depends, Query

from apps.api.app.core.auth import get_current_principal, get_current_user
from apps.api.app.domains.dashboard import service_dashboard
from apps.api.app.domains.dashboard.schemas_dashboard import (
    DashboardSummaryResponse,
    LakeActivityItem,
)
from apps.api.app.domains.identity.schemas_identity import ProfileOption

router = APIRouter(prefix="/api/v1/dashboard", tags=["Dashboard"])


@router.get("/summary", response_model=DashboardSummaryResponse)
def dashboard_summary(principal: dict = Depends(get_current_principal)):  # noqa: B008
    return service_dashboard.get_summary(principal)


@router.get("/profiles", response_model=list[ProfileOption])
def dashboard_profiles(_current_user: dict = Depends(get_current_user)):  # noqa: B008
    return service_dashboard.list_profiles()


# Lagos activos ordenados por su último registro subido (muestra o escena satelital).
# El catálogo de lagos activos es visible para cualquier usuario autenticado.
@router.get("/lake-activity", response_model=list[LakeActivityItem])
def dashboard_lake_activity(
    limit: Annotated[int, Query(ge=1, le=50)] = 5,
    _current_user: dict = Depends(get_current_user),  # noqa: B008
):
    return service_dashboard.list_lake_activity(limit)
