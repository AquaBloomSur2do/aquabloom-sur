"""SQL de auditoría y moderación (`library.audit`, `library.resource_reports`)."""

from __future__ import annotations

from typing import Any
from uuid import UUID

import psycopg

MAX_MODERATION_LIST_ITEMS = 100

_REPORT_COLUMNS = """
    rr.id, rr.version_id, rr.reported_by, rr.reason, rr.status,
    rr.resolved_by, rr.resolution, rr.created_at, rr.resolved_at
"""


def get_resource_org(
    connection: psycopg.Connection, resource_id: UUID | str
) -> dict[str, Any] | None:
    """Identificador y organización de un recurso."""
    return connection.execute(
        """
        SELECT id, organization_id, owner_id
        FROM library.resources
        WHERE id = %s
        """,
        (str(resource_id),),
    ).fetchone()


def get_version_in_resource(
    connection: psycopg.Connection,
    *,
    resource_id: UUID | str,
    version_id: UUID | str,
) -> dict[str, Any] | None:
    """Versión perteneciente al recurso indicado con los datos de visibilidad."""
    return connection.execute(
        """
        SELECT v.id AS version_id, v.resource_id, v.status, v.visibility,
               r.organization_id, r.owner_id
        FROM library.versions AS v
        JOIN library.resources AS r ON r.id = v.resource_id
        WHERE v.id = %s AND r.id = %s
        """,
        (str(version_id), str(resource_id)),
    ).fetchone()


def list_audit_events(
    connection: psycopg.Connection,
    resource_id: UUID | str,
    *,
    limit: int = MAX_MODERATION_LIST_ITEMS,
) -> list[dict[str, Any]]:
    """Últimos eventos de auditoría del recurso, del más reciente al más antiguo."""
    return connection.execute(
        """
        SELECT id, organization_id, resource_id, version_id,
               actor_id, correlation_id, action, created_at
        FROM library.audit
        WHERE resource_id = %s
        ORDER BY created_at DESC, id DESC
        LIMIT %s
        """,
        (str(resource_id), limit),
    ).fetchall()


def list_resource_reports(
    connection: psycopg.Connection,
    resource_id: UUID | str,
    *,
    limit: int = MAX_MODERATION_LIST_ITEMS,
) -> list[dict[str, Any]]:
    """Últimos reportes de todas las versiones del recurso."""
    return connection.execute(
        f"""
        SELECT {_REPORT_COLUMNS}
        FROM library.resource_reports AS rr
        JOIN library.versions AS v ON v.id = rr.version_id
        WHERE v.resource_id = %s
        ORDER BY rr.created_at DESC, rr.id DESC
        LIMIT %s
        """,
        (str(resource_id), limit),
    ).fetchall()


def lock_user_version_report(
    connection: psycopg.Connection,
    *,
    user_id: UUID | str,
    version_id: UUID | str,
) -> None:
    """Serializa la creación de reportes por usuario y versión hasta el COMMIT."""
    connection.execute(
        "SELECT pg_advisory_xact_lock(hashtext(%s), hashtext(%s))",
        (str(user_id), str(version_id)),
    )


def has_open_report_by_user(
    connection: psycopg.Connection,
    *,
    version_id: UUID | str,
    user_id: UUID | str,
) -> bool:
    """Indica si el usuario ya tiene un reporte abierto en esa versión."""
    row = connection.execute(
        """
        SELECT 1
        FROM library.resource_reports
        WHERE version_id = %s AND reported_by = %s AND status = 'open'
        LIMIT 1
        """,
        (str(version_id), str(user_id)),
    ).fetchone()
    return row is not None


def insert_resource_report(
    connection: psycopg.Connection,
    *,
    report_id: UUID,
    version_id: UUID,
    reported_by: UUID,
    reason: str,
) -> dict[str, Any]:
    """Inserta un reporte en estado `open` y devuelve la fila creada."""
    return connection.execute(
        """
        INSERT INTO library.resource_reports (
            id, version_id, reported_by, reason, status
        )
        VALUES (%s, %s, %s, %s, 'open')
        RETURNING id, version_id, reported_by, reason, status,
                  resolved_by, resolution, created_at, resolved_at
        """,
        (report_id, version_id, reported_by, reason),
    ).fetchone()


def get_report_for_update(
    connection: psycopg.Connection, report_id: UUID | str
) -> dict[str, Any] | None:
    """Bloquea el reporte con `FOR UPDATE` junto a su versión y recurso."""
    return connection.execute(
        """
        SELECT rr.id, rr.version_id, rr.reported_by, rr.reason, rr.status,
               rr.resolved_by, rr.resolution, rr.created_at, rr.resolved_at,
               v.resource_id, v.status AS version_status, v.visibility,
               r.organization_id, r.owner_id
        FROM library.resource_reports AS rr
        JOIN library.versions AS v ON v.id = rr.version_id
        JOIN library.resources AS r ON r.id = v.resource_id
        WHERE rr.id = %s
        FOR UPDATE OF rr
        """,
        (str(report_id),),
    ).fetchone()


def mark_report_resolved(
    connection: psycopg.Connection,
    *,
    report_id: UUID | str,
    resolved_by: UUID,
    resolution: str,
) -> dict[str, Any]:
    """Marca un reporte abierto como resuelto y devuelve la fila actualizada."""
    return connection.execute(
        """
        UPDATE library.resource_reports
        SET status = 'resolved',
            resolved_by = %s,
            resolved_at = now(),
            resolution = %s
        WHERE id = %s
        RETURNING id, version_id, reported_by, reason, status,
                  resolved_by, resolution, created_at, resolved_at
        """,
        (resolved_by, resolution, str(report_id)),
    ).fetchone()


def insert_audit_event(
    connection: psycopg.Connection,
    *,
    audit_id: UUID,
    organization_id: UUID,
    resource_id: UUID,
    version_id: UUID,
    actor_id: UUID,
    action: str,
    correlation_id: UUID,
) -> None:
    """Registra un evento en `library.audit` dentro de la misma transacción."""
    connection.execute(
        """
        INSERT INTO library.audit (
            id, organization_id, resource_id, version_id,
            actor_id, action, correlation_id
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        """,
        (
            audit_id,
            organization_id,
            resource_id,
            version_id,
            actor_id,
            action,
            correlation_id,
        ),
    )
