from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status

from apps.api.app.core.auth import verify_supabase_jwt
from apps.api.app.core.database import supabase
from apps.api.app.domains.reports.schemas_reports import (
    ResourceReportCreate,
    ResourceReportResolution,
    ResourceReportResponse,
)
from apps.api.app.domains.reports.service_reports import (
    create_resource_report,
    get_resource_report,
    list_resource_reports,
    resolve_resource_report,
)

router = APIRouter(prefix="/api/v1/reports", tags=["Reports"])

REPORTS_DEFAULT_LIMIT = 20
REPORTS_MAX_LIMIT = 100


def _require_database():
    if supabase is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Servicio de base de datos no disponible.",
        )
    return supabase


def _get_requester_id(payload: dict) -> UUID:
    """Única extracción del solicitante: `sub` del JWT como UUID (401 si falta)."""
    try:
        return UUID(str(payload["sub"]))
    except (KeyError, TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token sin un identificador de usuario válido.",
        ) from exc


@router.post(
    "",
    response_model=ResourceReportResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_report(
    report: ResourceReportCreate,
    payload: dict = Depends(verify_supabase_jwt),  # noqa: B008
):
    requester_id = _get_requester_id(payload)
    return create_resource_report(_require_database(), report, requester_id)


@router.get("", response_model=list[ResourceReportResponse])
def list_reports(
    limit: int = Query(
        REPORTS_DEFAULT_LIMIT,
        ge=1,
        le=REPORTS_MAX_LIMIT,
        description="Máximo de reportes por página.",
    ),
    offset: int = Query(0, ge=0, description="Reportes a omitir."),
    payload: dict = Depends(verify_supabase_jwt),  # noqa: B008
):
    requester_id = _get_requester_id(payload)
    return list_resource_reports(
        _require_database(), requester_id, limit=limit, offset=offset
    )


@router.get("/{report_id}", response_model=ResourceReportResponse)
def read_report(
    report_id: UUID,
    payload: dict = Depends(verify_supabase_jwt),  # noqa: B008
):
    requester_id = _get_requester_id(payload)
    return get_resource_report(_require_database(), report_id, requester_id)


@router.patch("/{report_id}/resolve", response_model=ResourceReportResponse)
def resolve_report(
    report_id: UUID,
    resolution: ResourceReportResolution,
    payload: dict = Depends(verify_supabase_jwt),  # noqa: B008
):
    requester_id = _get_requester_id(payload)
    return resolve_resource_report(
        _require_database(), report_id, resolution, requester_id
    )
