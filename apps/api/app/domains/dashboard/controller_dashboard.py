from fastapi import APIRouter, Depends

from apps.api.app.core.auth import get_current_principal, get_current_user
from apps.api.app.domains.dashboard import service_dashboard
from apps.api.app.domains.dashboard.schemas_dashboard import DashboardSummaryResponse
from apps.api.app.domains.identity.schemas_identity import ProfileOption

router = APIRouter(prefix="/api/v1/dashboard", tags=["Dashboard"])


@router.get("/summary", response_model=DashboardSummaryResponse)
def dashboard_summary(principal: dict = Depends(get_current_principal)):  # noqa: B008
    return service_dashboard.get_summary(principal)


@router.get("/profiles", response_model=list[ProfileOption])
def dashboard_profiles(_current_user: dict = Depends(get_current_user)):  # noqa: B008
    return service_dashboard.list_profiles()
