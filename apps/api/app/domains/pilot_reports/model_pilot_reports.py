"""SQL de informes piloto (`scientific.pilot_reports`).

Regla de visibilidad (la misma en el detalle, en el listado y en B4/B5):
- el usuario tiene membresía EFECTIVA (usuario, membresía y organización activos) en la
  organización del informe, y
- el informe es `organization`, o es `private` y el usuario es su propietario.

`get_visible_report(user_id, report_id)` es el punto de entrada para B4 (exportar) y
B5 (referencias): devuelve `None` tanto si el informe no existe como si no es visible,
para que ambos casos respondan 404 sin revelar su existencia.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

import psycopg

from apps.api.app.core.database import Jsonb, get_db_connection

REPORT_COLUMNS = """
    r.id, r.organization_id, r.owner_id, r.visibility, r.title, r.method,
    r.limitations, r.estimate_id, r.payload, r.created_at
"""

LIST_COLUMNS = """
    r.id, r.organization_id, r.owner_id, r.visibility, r.title, r.estimate_id,
    r.created_at
"""

# Predicado de visibilidad sobre `scientific.pilot_reports AS r`; parámetro `user_id`.
VISIBLE_REPORT_SQL = """
(
    EXISTS (
        SELECT 1
        FROM public.memberships AS m
        JOIN public.organizations AS o ON o.id = m.organization_id
        JOIN public.users AS u ON u.id = m.user_id
        WHERE m.user_id = %(user_id)s
          AND m.organization_id = r.organization_id
          AND u.status = 'active'
          AND m.status = 'active'
          AND o.status = 'active'
    )
    AND (r.visibility = 'organization' OR r.owner_id = %(user_id)s)
)
"""


def get_visible_report(
    user_id: UUID | str,
    report_id: UUID | str,
    *,
    connection: psycopg.Connection | None = None,
) -> dict[str, Any] | None:
    """Informe completo si el usuario puede verlo; `None` si no existe o no es visible."""
    query = f"""
        SELECT {REPORT_COLUMNS}
        FROM scientific.pilot_reports AS r
        WHERE r.id = %(report_id)s AND {VISIBLE_REPORT_SQL}
    """
    params = {"user_id": str(user_id), "report_id": str(report_id)}
    if connection is not None:
        return connection.execute(query, params).fetchone()
    with get_db_connection() as own_connection:
        return own_connection.execute(query, params).fetchone()


def list_visible_reports(
    connection: psycopg.Connection, *, user_id: UUID | str, limit: int, offset: int
) -> list[dict[str, Any]]:
    """Página de informes visibles, del más nuevo al más antiguo (filtro antes de paginar)."""
    return connection.execute(
        f"""
        SELECT {LIST_COLUMNS}
        FROM scientific.pilot_reports AS r
        WHERE {VISIBLE_REPORT_SQL}
        ORDER BY r.created_at DESC, r.id DESC
        LIMIT %(limit)s OFFSET %(offset)s
        """,
        {"user_id": str(user_id), "limit": limit, "offset": offset},
    ).fetchall()


def get_estimate(
    connection: psycopg.Connection, estimate_id: UUID | str
) -> dict[str, Any] | None:
    """Estimación histórica con la versión de su modelo y la organización de su lago."""
    return connection.execute(
        """
        SELECT e.id, e.model_id, e.lake_id, e.station_id, e.payload, e.created_at,
               m.version AS model_version,
               l.organization_id AS lake_organization_id
        FROM scientific.backprop_estimates AS e
        JOIN scientific.backprop_models AS m ON m.id = e.model_id
        JOIN public.lakes AS l ON l.id = e.lake_id
        WHERE e.id = %s
        """,
        (str(estimate_id),),
    ).fetchone()


def lock_owner_reports(
    connection: psycopg.Connection, *, organization_id: UUID, owner_id: UUID
) -> None:
    """Serializa las altas del mismo propietario en la organización (límite de informes)."""
    connection.execute(
        "SELECT pg_advisory_xact_lock(hashtext(%s))",
        (f"pilot_reports:{organization_id}:{owner_id}",),
    )


def count_owner_reports(
    connection: psycopg.Connection, *, organization_id: UUID, owner_id: UUID
) -> int:
    row = connection.execute(
        """
        SELECT count(*) AS total
        FROM scientific.pilot_reports
        WHERE organization_id = %s AND owner_id = %s
        """,
        (str(organization_id), str(owner_id)),
    ).fetchone()
    return int(row["total"])


def insert_report(
    connection: psycopg.Connection,
    *,
    report_id: UUID,
    organization_id: UUID,
    owner_id: UUID,
    visibility: str,
    title: str,
    method: str,
    limitations: str,
    estimate_id: UUID,
    payload: dict[str, Any],
) -> dict[str, Any]:
    return connection.execute(
        f"""
        INSERT INTO scientific.pilot_reports AS r (
            id, organization_id, owner_id, visibility, title, method, limitations,
            estimate_id, payload
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
        RETURNING {REPORT_COLUMNS}
        """,
        (
            str(report_id),
            str(organization_id),
            str(owner_id),
            visibility,
            title,
            method,
            limitations,
            str(estimate_id),
            Jsonb(payload),
        ),
    ).fetchone()


def insert_report_audit_event(
    connection: psycopg.Connection,
    *,
    actor_id: UUID,
    report_id: UUID,
    organization_id: UUID,
    metadata: dict[str, Any],
) -> None:
    """Evento `CREATE`/`pilot_report` en `public.audit_events` (misma transacción)."""
    connection.execute(
        """
        INSERT INTO public.audit_events
            (actor, action, resource_type, resource_id, organization_id, metadata)
        VALUES (%s, 'CREATE', 'pilot_report', %s, %s, %s)
        """,
        (str(actor_id), str(report_id), str(organization_id), Jsonb(metadata)),
    )
