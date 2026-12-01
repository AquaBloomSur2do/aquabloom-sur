"""SQL de observaciones espectrales sobre `satellite.spectral_observations`.

- `sample_id` NO tiene FK declarada en el esquema desplegado: la existencia de la
  muestra se valida aquí, en la misma transacción que el `INSERT`.
- `bands` es `jsonb`: se escribe con `Jsonb(dict)`, nunca con `json.dumps`.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

import psycopg

from apps.api.app.core.database import Jsonb, get_db_connection

_OBSERVATION_COLUMNS = """
    o.id, o.scene_id, o.sample_id, o.bands, o.spectral_index, o.index_value,
    o.unit, o.quality
"""


def get_scene_scope(
    connection: psycopg.Connection, scene_id: UUID | str
) -> dict[str, Any] | None:
    """Escena con su lago ACTIVO y la organización del lago (o `None`).

    `FOR SHARE OF l`: el lago no se puede desactivar mientras se inserta.
    """
    return connection.execute(
        """
        SELECT s.id AS scene_id, l.id AS lake_id, l.organization_id
        FROM satellite.scenes AS s
        JOIN public.lakes AS l ON l.id = s.lake_id
        WHERE s.id = %s AND l.status = 'active'
        FOR SHARE OF l
        """,
        (str(scene_id),),
    ).fetchone()


def get_sample_lake(
    connection: psycopg.Connection, sample_id: UUID | str
) -> dict[str, Any] | None:
    """Muestra y el lago de su estación (las muestras heredan el ámbito de su estación)."""
    return connection.execute(
        """
        SELECT sm.id AS sample_id, st.lake_id
        FROM public.samples AS sm
        JOIN public.stations AS st ON st.id = sm.station_id
        WHERE sm.id = %s
        """,
        (str(sample_id),),
    ).fetchone()


def insert_observation(
    connection: psycopg.Connection, data: dict[str, Any]
) -> dict[str, Any]:
    return connection.execute(
        f"""
        INSERT INTO satellite.spectral_observations AS o
            (scene_id, sample_id, bands, spectral_index, index_value, unit, quality)
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        RETURNING {_OBSERVATION_COLUMNS}
        """,
        (
            str(data["scene_id"]),
            str(data["sample_id"]),
            Jsonb(data["bands"]),
            data["spectral_index"],
            data["index_value"],
            data["unit"],
            data["quality"],
        ),
    ).fetchone()


def scene_scope(scene_id: UUID | str) -> dict[str, Any] | None:
    """Igual que `get_scene_scope`, para lecturas (sin bloqueo)."""
    with get_db_connection() as connection:
        return connection.execute(
            """
            SELECT s.id AS scene_id, l.id AS lake_id, l.organization_id
            FROM satellite.scenes AS s
            JOIN public.lakes AS l ON l.id = s.lake_id
            WHERE s.id = %s AND l.status = 'active'
            """,
            (str(scene_id),),
        ).fetchone()


def list_observations(
    *, scene_id: UUID | str, sample_id: UUID | str
) -> list[dict[str, Any]]:
    with get_db_connection() as connection:
        return connection.execute(
            f"""
            SELECT {_OBSERVATION_COLUMNS}
            FROM satellite.spectral_observations AS o
            WHERE o.scene_id = %s AND o.sample_id = %s
            ORDER BY o.created_at, o.id
            """,
            (str(scene_id), str(sample_id)),
        ).fetchall()
