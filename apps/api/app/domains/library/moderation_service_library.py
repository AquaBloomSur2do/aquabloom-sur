"""Reglas de negocio para auditoría y moderación de biblioteca (AQU-497)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from uuid import UUID, uuid4

from apps.api.app.core.database import get_db_connection
from apps.api.app.domains.library import access_service_library as access
from apps.api.app.domains.library import moderation_model_library as model
from apps.api.app.domains.library.moderation_schemas_library import (
    ResolveReportInput,
    ResourceReportInput,
)

ORGANIZATION_ADMIN_ROLE = "admin"
REPORT_CREATED_ACTION = "report_created"
REPORT_RESOLVED_ACTION = "report_resolved"


def _require_org_admin(actor: access.LibraryActor, organization_id: UUID) -> None:
    if actor.membership_role(organization_id) != ORGANIZATION_ADMIN_ROLE:
        raise access.LibraryForbiddenError(
            "Solo un administrador de la organización puede realizar esta acción."
        )


def get_resource_audit(
    resource_id: UUID, *, principal: Mapping[str, Any]
) -> dict[str, Any]:
    """Lista hasta 100 eventos de auditoría del recurso para administradores."""
    actor = access.load_actor(principal)
    with get_db_connection() as connection:
        resource = model.get_resource_org(connection, resource_id)
        if resource is None:
            raise access.LibraryNotFoundError("Recurso no encontrado.")
        _require_org_admin(actor, resource["organization_id"])
        items = model.list_audit_events(connection, resource_id)
    return {"items": items}


def create_version_report(
    resource_id: UUID,
    version_id: UUID,
    payload: ResourceReportInput,
    *,
    principal: Mapping[str, Any],
    correlation_id: str,
) -> dict[str, Any]:
    """Crea un reporte abierto sobre una versión publicada visible y lo audita."""
    actor = access.load_actor(principal)
    access.consume_library_write_attempt(actor.user_id)

    with get_db_connection() as connection:
        row = model.get_version_in_resource(
            connection, resource_id=resource_id, version_id=version_id
        )
        if row is None or not access.can_read_version(
            actor, access.VersionAccess.from_row(row)
        ):
            raise access.LibraryNotFoundError("Recurso o versión no disponible.")

        if row["status"] != access.PUBLISHED_STATUS:
            raise access.LibraryConflictError(
                "Solo se pueden reportar versiones publicadas."
            )

        model.lock_user_version_report(
            connection, user_id=actor.user_id, version_id=version_id
        )
        if model.has_open_report_by_user(
            connection, version_id=version_id, user_id=actor.user_id
        ):
            raise access.LibraryConflictError(
                "Ya tienes un reporte abierto para esta versión."
            )

        report = model.insert_resource_report(
            connection,
            report_id=uuid4(),
            version_id=version_id,
            reported_by=actor.user_id,
            reason=payload.reason,
        )
        model.insert_audit_event(
            connection,
            audit_id=uuid4(),
            organization_id=row["organization_id"],
            resource_id=resource_id,
            version_id=version_id,
            actor_id=actor.user_id,
            action=REPORT_CREATED_ACTION,
            correlation_id=access.audit_correlation_uuid(correlation_id),
        )
    return report


def get_resource_reports(
    resource_id: UUID, *, principal: Mapping[str, Any]
) -> dict[str, Any]:
    """Lista hasta 100 reportes asociados a las versiones de un recurso."""
    actor = access.load_actor(principal)
    with get_db_connection() as connection:
        resource = model.get_resource_org(connection, resource_id)
        if resource is None:
            raise access.LibraryNotFoundError("Recurso no encontrado.")
        _require_org_admin(actor, resource["organization_id"])
        items = model.list_resource_reports(connection, resource_id)
    return {"items": items}


def resolve_report(
    report_id: UUID,
    payload: ResolveReportInput,
    *,
    principal: Mapping[str, Any],
    correlation_id: str,
) -> dict[str, Any]:
    """Resuelve un reporte abierto con MFA reciente y registra auditoría."""
    actor = access.load_actor(principal)
    access.consume_library_write_attempt(actor.user_id)

    with get_db_connection() as connection:
        row = model.get_report_for_update(connection, report_id)
        if row is None:
            raise access.LibraryNotFoundError("Reporte no encontrado.")

        version_access = access.VersionAccess(
            organization_id=row["organization_id"],
            owner_id=row["owner_id"],
            status=row["version_status"],
            visibility=row["visibility"],
        )
        is_org_admin = (
            actor.membership_role(row["organization_id"]) == ORGANIZATION_ADMIN_ROLE
        )
        if not is_org_admin or not access.can_read_version(actor, version_access):
            raise access.LibraryForbiddenError(
                "Solo un administrador con acceso a la versión puede resolver reportes."
            )

        if row["status"] == "resolved":
            raise access.LibraryConflictError("El reporte ya fue resuelto.")

        resolved = model.mark_report_resolved(
            connection,
            report_id=report_id,
            resolved_by=actor.user_id,
            resolution=payload.reason,
        )
        model.insert_audit_event(
            connection,
            audit_id=uuid4(),
            organization_id=row["organization_id"],
            resource_id=row["resource_id"],
            version_id=row["version_id"],
            actor_id=actor.user_id,
            action=REPORT_RESOLVED_ACTION,
            correlation_id=access.audit_correlation_uuid(correlation_id),
        )
    return resolved
