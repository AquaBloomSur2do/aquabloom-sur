"""SQL de lagos sobre el esquema desplegado (`public.lakes`, `public.stations`,
`public.audit_events`).

- `geom` es GeoJSON en `jsonb`: se escribe con `Jsonb(dict)` y se lee como `dict`.
- `is_active` es una columna GENERADA desde `status`: nunca se escribe.
- Todo el SQL es parametrizado; los filtros opcionales usan `%(x)s IS NULL OR ...`.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

import psycopg
from psycopg import sql

from apps.api.app.core.database import Jsonb, fetch_one, get_db_connection

LAKES_NAME_UNIQUE_CONSTRAINT = "lakes_name_key"
LIKE_ESCAPE_CHAR = "!"
# Allowlist del PATCH: `is_active` es GENERADA y `id`/fechas no se editan.
PATCHABLE_LAKE_COLUMNS = frozenset({"name", "region", "description", "geom", "status"})

_COUNT_LAKES_SQL = """
    SELECT count(*) AS total
    FROM public.lakes AS l
    WHERE l.status = %(status)s
      AND (%(region)s::text IS NULL OR l.region = %(region)s)
      AND (%(pattern)s::text IS NULL OR l.name ILIKE %(pattern)s ESCAPE '!')
"""

_LIST_LAKES_SQL = """
    SELECT l.id, l.name, l.region, l.description, l.status,
           (SELECT count(*) FROM public.stations AS s WHERE s.lake_id = l.id)
               AS stations_count
    FROM public.lakes AS l
    WHERE l.status = %(status)s
      AND (%(region)s::text IS NULL OR l.region = %(region)s)
      AND (%(pattern)s::text IS NULL OR l.name ILIKE %(pattern)s ESCAPE '!')
    ORDER BY l.name, l.id
    LIMIT %(limit)s OFFSET %(offset)s
"""


def escape_like(value: str) -> str:
    """Escapa `%`, `_` y el carácter de escape para buscar el texto literal."""
    return (
        value.replace(LIKE_ESCAPE_CHAR, LIKE_ESCAPE_CHAR * 2)
        .replace("%", f"{LIKE_ESCAPE_CHAR}%")
        .replace("_", f"{LIKE_ESCAPE_CHAR}_")
    )


def list_lakes(
    *,
    status: str,
    region: str | None,
    name_contains: str | None,
    limit: int,
    offset: int,
) -> tuple[list[dict[str, Any]], int]:
    """Página de lagos y total con los mismos filtros, en una sola conexión."""
    params = {
        "status": status,
        "region": region,
        "pattern": f"%{escape_like(name_contains)}%" if name_contains else None,
        "limit": limit,
        "offset": offset,
    }
    with get_db_connection() as connection:
        total = connection.execute(_COUNT_LAKES_SQL, params).fetchone()["total"]
        rows = connection.execute(_LIST_LAKES_SQL, params).fetchall()
    return rows, total


def get_active_lake(lake_id: UUID | str) -> dict[str, Any] | None:
    """Lago ACTIVO por id (o `None`). Reutilizable por estaciones y escenas.

    Incluye `organization_id` para que otros dominios apliquen el ámbito
    organizacional; la respuesta pública de lagos no lo expone.
    """
    return fetch_one(
        """
        SELECT l.id, l.name, l.region, l.description, l.status, l.geom,
               l.organization_id, l.created_at, l.updated_at,
               (SELECT count(*) FROM public.stations AS s WHERE s.lake_id = l.id)
                   AS stations_count
        FROM public.lakes AS l
        WHERE l.id = %s AND l.is_active
        """,
        (str(lake_id),),
    )


def lock_lake(
    connection: psycopg.Connection, lake_id: UUID | str
) -> dict[str, Any] | None:
    """Lago por id, ACTIVO O NO, bloqueado hasta el fin de la transacción (o `None`).

    El bloqueo evita que dos PATCH/DELETE simultáneos se pisen al comparar los valores
    actuales con los nuevos.
    """
    return connection.execute(
        """
        SELECT l.id, l.name, l.region, l.description, l.status, l.geom,
               l.organization_id, l.created_at, l.updated_at,
               (SELECT count(*) FROM public.stations AS s WHERE s.lake_id = l.id)
                   AS stations_count
        FROM public.lakes AS l
        WHERE l.id = %s
        FOR UPDATE OF l
        """,
        (str(lake_id),),
    ).fetchone()


def update_lake(
    connection: psycopg.Connection,
    lake_id: UUID | str,
    changes: dict[str, Any],
) -> dict[str, Any]:
    """Aplica `changes` (columnas de la allowlist) y renueva `updated_at`.

    `geom` se escribe con `Jsonb(dict)`; `is_active` se recalcula solo desde `status`.
    """
    if not changes or not set(changes) <= PATCHABLE_LAKE_COLUMNS:
        raise ValueError("La actualización contiene columnas no permitidas.")
    assignments = [
        sql.SQL("{} = %s").format(sql.Identifier(column)) for column in changes
    ]
    values = [
        Jsonb(value) if column == "geom" else value
        for column, value in changes.items()
    ]
    query = sql.SQL(
        """
        UPDATE public.lakes AS l
        SET {}, updated_at = timezone('utc'::text, now())
        WHERE l.id = %s
        RETURNING l.id, l.name, l.region, l.description, l.status, l.geom,
                  l.organization_id, l.created_at, l.updated_at,
                  (SELECT count(*) FROM public.stations AS s WHERE s.lake_id = l.id)
                      AS stations_count
        """
    ).format(sql.SQL(", ").join(assignments))
    return connection.execute(query, (*values, str(lake_id))).fetchone()


def insert_lake(
    connection: psycopg.Connection,
    *,
    name: str,
    region: str,
    description: str | None,
    geom: dict[str, Any],
) -> dict[str, Any]:
    """Inserta el lago (estado por defecto `active`) dentro de la transacción dada."""
    return connection.execute(
        """
        INSERT INTO public.lakes (name, region, description, geom)
        VALUES (%s, %s, %s, %s)
        RETURNING id, name, region, description, status, geom, organization_id,
                  created_at, updated_at
        """,
        (name, region, description, Jsonb(geom)),
    ).fetchone()


def insert_lake_audit_event(
    connection: psycopg.Connection,
    *,
    actor_id: UUID | str,
    action: str,
    lake_id: UUID | str,
    organization_id: UUID | str | None,
    metadata: dict[str, Any],
) -> None:
    """Registra el evento en `public.audit_events` dentro de la misma transacción."""
    connection.execute(
        """
        INSERT INTO public.audit_events
            (actor, action, resource_type, resource_id, organization_id, metadata)
        VALUES (%s, %s, 'lake', %s, %s, %s)
        """,
        (
            str(actor_id),
            action,
            str(lake_id),
            str(organization_id) if organization_id is not None else None,
            Jsonb(metadata),
        ),
    )
