"""SQL de escenas sobre `satellite.scenes` (esquema desplegado).

- `capture_date` es una columna GENERADA desde `acquisition_date`: nunca se escribe
  ni se expone.
- SQL parametrizado; total y página se leen en la misma conexión.
"""

from __future__ import annotations

from datetime import date
from typing import Any
from uuid import UUID

import psycopg

from apps.api.app.core.database import Jsonb, get_db_connection

SCENES_LAKE_IDENTIFIER_UNIQUE_CONSTRAINT = "scenes_lake_identifier_unique"

_COUNT_SCENES_SQL = """
    SELECT count(*) AS total
    FROM satellite.scenes AS s
    WHERE s.lake_id = %(lake_id)s
      AND s.acquisition_date BETWEEN %(start_date)s AND %(end_date)s
"""

_LIST_SCENES_SQL = """
    SELECT s.id, s.lake_id, s.scene_identifier, s.acquisition_date, s.created_at
    FROM satellite.scenes AS s
    WHERE s.lake_id = %(lake_id)s
      AND s.acquisition_date BETWEEN %(start_date)s AND %(end_date)s
    ORDER BY s.acquisition_date DESC, s.created_at DESC, s.id
    LIMIT %(limit)s OFFSET %(offset)s
"""


def list_lake_scenes(
    *,
    lake_id: UUID | str,
    start_date: date,
    end_date: date,
    limit: int,
    offset: int,
) -> tuple[list[dict[str, Any]], int]:
    """Escenas del lago en el rango INCLUSIVO, por adquisición descendente."""
    params = {
        "lake_id": str(lake_id),
        "start_date": start_date,
        "end_date": end_date,
        "limit": limit,
        "offset": offset,
    }
    with get_db_connection() as connection:
        total = connection.execute(_COUNT_SCENES_SQL, params).fetchone()["total"]
        rows = connection.execute(_LIST_SCENES_SQL, params).fetchall()
    return rows, total


def lock_active_lake(
    connection: psycopg.Connection, lake_id: UUID | str
) -> dict[str, Any] | None:
    """Lago ACTIVO por id, con `FOR SHARE`: nadie lo desactiva mientras se inserta."""
    return connection.execute(
        """
        SELECT l.id, l.organization_id
        FROM public.lakes AS l
        WHERE l.id = %s AND l.status = 'active'
        FOR SHARE
        """,
        (str(lake_id),),
    ).fetchone()


def insert_scene(
    connection: psycopg.Connection,
    *,
    lake_id: UUID | str,
    scene_identifier: str,
    acquisition_date: date,
    provider: str,
    metadata: dict[str, Any],
) -> dict[str, Any]:
    """Inserta en `satellite.scenes` (sin `capture_date`) y devuelve el `SceneOut`."""
    return connection.execute(
        """
        INSERT INTO satellite.scenes
            (lake_id, scene_identifier, acquisition_date, provider, metadata)
        VALUES (%s, %s, %s, %s, %s)
        RETURNING id, lake_id, scene_identifier, acquisition_date, created_at
        """,
        (str(lake_id), scene_identifier, acquisition_date, provider, Jsonb(metadata)),
    ).fetchone()


def insert_scene_audit_event(
    connection: psycopg.Connection,
    *,
    actor_id: UUID | str,
    scene_id: UUID | str,
    organization_id: UUID | str | None,
    changed_fields: list[str],
) -> None:
    """Registra el alta en `public.audit_events` dentro de la misma transacción."""
    connection.execute(
        """
        INSERT INTO public.audit_events
            (actor, action, resource_type, resource_id, organization_id, metadata)
        VALUES (%s, 'create', 'scene', %s, %s, %s)
        """,
        (
            str(actor_id),
            str(scene_id),
            str(organization_id) if organization_id is not None else None,
            Jsonb({"changed_fields": changed_fields}),
        ),
    )
