from uuid import UUID

from postgrest.exceptions import APIError

REPORT_COLUMNS = (
    "id, resource_type, resource_id, reported_by, reason, details, "
    "status, resolution_reason, resolved_by, resolved_at, created_at, updated_at"
)

RESOURCE_TABLES = {
    "lake": "lakes",
    "station": "stations",
}


class ReportsRepositoryError(RuntimeError):
    """Error al consultar o persistir datos del dominio de reportes."""


def has_active_moderator_membership(
    client, user_id: UUID, allowed_roles: set[str]
) -> bool:
    try:
        memberships_response = (
            client.table("memberships")
            .select("organization_id, role")
            .eq("user_id", str(user_id))
            .eq("status", "active")
            .in_("role", list(allowed_roles))
            .execute()
        )
        memberships = memberships_response.data or []
        organization_ids = [
            str(row["organization_id"])
            for row in memberships
            if row.get("organization_id") is not None
        ]
        if not organization_ids:
            return False

        organizations_response = (
            client.table("organizations")
            .select("id")
            .in_("id", organization_ids)
            .eq("status", "active")
            .limit(1)
            .execute()
        )
    except APIError as exc:
        raise ReportsRepositoryError(
            "Error al validar membresía de moderador."
        ) from exc

    return bool(organizations_response.data)


def resource_exists(client, resource_type: str, resource_id: UUID) -> bool:
    table_name = RESOURCE_TABLES[resource_type]
    try:
        response = (
            client.table(table_name)
            .select("id")
            .eq("id", str(resource_id))
            .limit(1)
            .execute()
        )
    except APIError as exc:
        raise ReportsRepositoryError(
            "Error al verificar el recurso reportado."
        ) from exc

    return bool(response.data)


def insert_resource_report(client, report_data: dict) -> dict | None:
    try:
        response = (
            client.table("resource_reports")
            .insert(report_data)
            .select(REPORT_COLUMNS)
            .execute()
        )
    except APIError as exc:
        raise ReportsRepositoryError("Error al guardar el reporte.") from exc

    return response.data[0] if response.data else None


def fetch_resource_report(client, report_id: UUID) -> dict | None:
    try:
        response = (
            client.table("resource_reports")
            .select(REPORT_COLUMNS)
            .eq("id", str(report_id))
            .limit(1)
            .execute()
        )
    except APIError as exc:
        raise ReportsRepositoryError("Error al obtener el reporte.") from exc

    return response.data[0] if response.data else None


def update_open_resource_report(
    client, report_id: UUID, update_data: dict
) -> dict | None:
    try:
        response = (
            client.table("resource_reports")
            .update(update_data)
            .eq("id", str(report_id))
            .eq("status", "open")
            .select(REPORT_COLUMNS)
            .execute()
        )
    except APIError as exc:
        raise ReportsRepositoryError("Error al resolver el reporte.") from exc

    return response.data[0] if response.data else None
