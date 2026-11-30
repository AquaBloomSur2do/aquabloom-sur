"""Acceso a datos del dominio de reportes (S3-71 / S3-63).

Única capa que consulta Supabase/PostgREST para `resource_reports`,
`memberships`, `organizations`, `lakes` y `stations`. No conoce HTTP: traduce
los errores de PostgREST y de red a `ReportsDataAccessError`.
"""

from collections.abc import Iterable
from typing import Any
from uuid import UUID

import httpx
from postgrest.exceptions import APIError

# Columnas del contrato `ResourceReportResponse` (sin `select("*")`).
REPORT_COLUMNS: tuple[str, ...] = (
    "id",
    "resource_type",
    "resource_id",
    "reported_by",
    "reason",
    "details",
    "status",
    "resolution_reason",
    "resolved_by",
    "resolved_at",
    "created_at",
    "updated_at",
)
REPORT_SELECT = ", ".join(REPORT_COLUMNS)

RESOURCE_TABLES = {"lake": "lakes", "station": "stations"}


class ReportsDataAccessError(Exception):
    """La base de datos rechazó o no pudo completar la operación."""


def _execute(query) -> list[dict[str, Any]]:
    try:
        response = query.execute()
    except APIError as exc:
        raise ReportsDataAccessError(
            f"PostgREST rechazó la operación ({getattr(exc, 'code', None)})."
        ) from exc
    except httpx.HTTPError as exc:
        raise ReportsDataAccessError("No se pudo contactar la base de datos.") from exc
    return list(response.data or [])


def resource_exists(client, resource_type: str, resource_id: UUID) -> bool:
    table = RESOURCE_TABLES[resource_type]
    rows = _execute(
        client.table(table).select("id").eq("id", str(resource_id)).limit(1)
    )
    return bool(rows)


def insert_report(client, report_data: dict[str, Any]) -> dict[str, Any] | None:
    rows = _execute(client.table("resource_reports").insert(report_data))
    return rows[0] if rows else None


def get_report_by_id(client, report_id: UUID) -> dict[str, Any] | None:
    rows = _execute(
        client.table("resource_reports")
        .select(REPORT_SELECT)
        .eq("id", str(report_id))
        .limit(1)
    )
    return rows[0] if rows else None


def list_reports_by_reporters(
    client,
    reporter_ids: Iterable[str],
    *,
    limit: int,
    offset: int,
) -> list[dict[str, Any]]:
    reporters = sorted(set(reporter_ids))
    if not reporters:
        return []
    return _execute(
        client.table("resource_reports")
        .select(REPORT_SELECT)
        .in_("reported_by", reporters)
        .order("created_at", desc=True)
        .range(offset, offset + limit - 1)
    )


def get_moderated_organization_ids(
    client, user_id: UUID, moderator_roles: Iterable[str]
) -> list[str]:
    """Organizaciones activas donde el usuario tiene membresía activa de moderador."""
    memberships = _execute(
        client.table("memberships")
        .select("organization_id")
        .eq("user_id", str(user_id))
        .eq("status", "active")
        .in_("role", sorted(moderator_roles))
    )
    organization_ids = sorted(
        {str(row["organization_id"]) for row in memberships if row.get("organization_id")}
    )
    if not organization_ids:
        return []
    organizations = _execute(
        client.table("organizations")
        .select("id")
        .in_("id", organization_ids)
        .eq("status", "active")
    )
    return sorted({str(row["id"]) for row in organizations})


def get_active_member_ids(client, organization_ids: Iterable[str]) -> set[str]:
    organizations = sorted(set(organization_ids))
    if not organizations:
        return set()
    rows = _execute(
        client.table("memberships")
        .select("user_id")
        .in_("organization_id", organizations)
        .eq("status", "active")
    )
    return {str(row["user_id"]) for row in rows if row.get("user_id")}


def mark_report_resolved(
    client, report_id: UUID, resolution_data: dict[str, Any]
) -> dict[str, Any] | None:
    rows = _execute(
        client.table("resource_reports")
        .update(resolution_data)
        .eq("id", str(report_id))
        .eq("status", "open")
    )
    return rows[0] if rows else None
