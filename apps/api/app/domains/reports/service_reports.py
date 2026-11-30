from datetime import UTC, datetime
from uuid import UUID

from fastapi import HTTPException, status

from apps.api.app.domains.reports import model_reports
from apps.api.app.domains.reports.model_reports import ReportsDataAccessError
from apps.api.app.domains.reports.schemas_reports import (
    ResourceReportCreate,
    ResourceReportResolution,
)

# Roles con capacidad de moderación. Se validan contra `memberships` en BD
# (activa + organización activa); los claims del JWT no otorgan moderación.
MODERATOR_ROLES = frozenset({"admin", "administrador", "supervisor"})

# Política anti-enumeración: un reporte ajeno no autorizado responde igual que
# uno inexistente.
REPORT_NOT_FOUND_DETAIL = "El reporte no existe."


def _database_unavailable() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="Servicio de base de datos no disponible.",
    )


def _report_not_found() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail=REPORT_NOT_FOUND_DETAIL,
    )


def _moderated_reporter_ids(client, moderator_id: UUID) -> set[str]:
    """Autores visibles por moderación: miembros activos de sus organizaciones moderadas."""
    organization_ids = model_reports.get_moderated_organization_ids(
        client, moderator_id, MODERATOR_ROLES
    )
    return model_reports.get_active_member_ids(client, organization_ids)


def create_resource_report(
    client, payload: ResourceReportCreate, reporter_id: UUID
) -> dict:
    try:
        if not model_reports.resource_exists(
            client, payload.resource_type, payload.resource_id
        ):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="El recurso reportado no existe.",
            )
        created = model_reports.insert_report(
            client,
            {
                "resource_type": payload.resource_type,
                "resource_id": str(payload.resource_id),
                "reported_by": str(reporter_id),
                "reason": payload.reason,
                "details": payload.details,
                "status": "open",
            },
        )
    except ReportsDataAccessError as exc:
        raise _database_unavailable() from exc

    if created is None:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="No se devolvieron datos al guardar el reporte.",
        )
    return created


def list_resource_reports(
    client, requester_id: UUID, *, limit: int, offset: int
) -> list[dict]:
    try:
        visible_reporters = {str(requester_id)}
        visible_reporters |= _moderated_reporter_ids(client, requester_id)
        return model_reports.list_reports_by_reporters(
            client, visible_reporters, limit=limit, offset=offset
        )
    except ReportsDataAccessError as exc:
        raise _database_unavailable() from exc


def get_resource_report(client, report_id: UUID, requester_id: UUID) -> dict:
    try:
        report = model_reports.get_report_by_id(client, report_id)
        if report is None:
            raise _report_not_found()
        reporter = str(report["reported_by"])
        if reporter == str(requester_id):
            return report
        if reporter not in _moderated_reporter_ids(client, requester_id):
            raise _report_not_found()
        return report
    except ReportsDataAccessError as exc:
        raise _database_unavailable() from exc


def resolve_resource_report(
    client,
    report_id: UUID,
    resolution: ResourceReportResolution,
    moderator_id: UUID,
) -> dict:
    try:
        moderated_reporters = _moderated_reporter_ids(client, moderator_id)
        if not moderated_reporters:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Solo un moderador puede resolver reportes.",
            )

        report = model_reports.get_report_by_id(client, report_id)
        if report is None or str(report["reported_by"]) not in moderated_reporters:
            raise _report_not_found()
        if report["status"] != "open":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="El reporte ya fue resuelto.",
            )

        resolved_at = datetime.now(UTC).isoformat()
        resolved = model_reports.mark_report_resolved(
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
    except ReportsDataAccessError as exc:
        raise _database_unavailable() from exc

    if resolved is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="El reporte ya no está abierto.",
        )
    return resolved
