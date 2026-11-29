from datetime import UTC, datetime
from uuid import UUID

from fastapi import HTTPException, status

from apps.api.app.domains.reports.model_reports import (
    ReportsRepositoryError,
    fetch_resource_report,
    has_active_moderator_membership,
    insert_resource_report,
    resource_exists,
    update_open_resource_report,
)
from apps.api.app.domains.reports.schemas_reports import (
    ResourceReportCreate,
    ResourceReportResolution,
)

MODERATOR_ROLES = {"admin", "administrador", "supervisor"}


def _is_moderator(client, user_id: UUID) -> bool:
    try:
        return has_active_moderator_membership(client, user_id, MODERATOR_ROLES)
    except ReportsRepositoryError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Error al consultar los permisos de moderación.",
        ) from exc


def _get_report(client, report_id: UUID) -> dict:
    try:
        report = fetch_resource_report(client, report_id)
    except ReportsRepositoryError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Error al consultar el reporte en base de datos.",
        ) from exc

    if not report:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="El reporte no existe.",
        )
    return report


def create_resource_report(
    client, payload: ResourceReportCreate, reporter_id: UUID
) -> dict:
    try:
        exists = resource_exists(client, payload.resource_type, payload.resource_id)
    except ReportsRepositoryError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Error al verificar el recurso reportado.",
        ) from exc

    if not exists:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="El recurso reportado no existe.",
        )

    report_data = {
        "resource_type": payload.resource_type,
        "resource_id": str(payload.resource_id),
        "reported_by": str(reporter_id),
        "reason": payload.reason,
        "details": payload.details,
        "status": "open",
    }
    try:
        created = insert_resource_report(client, report_data)
    except ReportsRepositoryError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Error al guardar el reporte en base de datos.",
        ) from exc

    if not created:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="No se devolvieron datos al guardar el reporte.",
        )
    return created


def get_resource_report(client, report_id: UUID, requester_id: UUID) -> dict:
    report = _get_report(client, report_id)
    if str(requester_id) != str(report["reported_by"]) and not _is_moderator(
        client, requester_id
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No tienes permisos para consultar este reporte.",
        )
    return report


def resolve_resource_report(
    client,
    report_id: UUID,
    resolution: ResourceReportResolution,
    moderator_id: UUID,
) -> dict:
    if not _is_moderator(client, moderator_id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Solo un moderador puede resolver reportes.",
        )

    report = _get_report(client, report_id)
    if str(report["reported_by"]) == str(moderator_id):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No puedes resolver un reporte creado por ti mismo.",
        )

    if report["status"] != "open":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="El reporte ya fue resuelto.",
        )

    resolved_at = datetime.now(UTC).isoformat()
    try:
        updated = update_open_resource_report(
            client,
            report_id,
            {
                "status": "resolved",
                "resolution_reason": resolution.resolution_reason,
                "resolved_by": str(moderator_id),
                "resolved_at": resolved_at,
                "updated_at": resolved_at,
            },
        )
    except ReportsRepositoryError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Error al resolver el reporte en base de datos.",
        ) from exc

    if not updated:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="El reporte ya no está abierto.",
        )
    return updated
