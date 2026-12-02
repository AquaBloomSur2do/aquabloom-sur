"""SQL de muestras in situ sobre `public.samples` (PostgreSQL, sin Supabase).

- `public.samples` no tiene `organization_id`: el ámbito sale de la estación → lago
  → `lakes.organization_id`.
- La visibilidad se filtra EN EL SQL, antes de paginar, así `total` cuenta solo lo
  que el usuario puede ver.
- `metadata` es `jsonb`: se escribe con `Jsonb(dict)`. La cuarentena se lee con una
  comparación `jsonb` (nunca con un cast a boolean, que fallaría con datos viejos).
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

import psycopg

from apps.api.app.core.database import Jsonb

SAMPLE_COLUMNS = (
    "sm.id, sm.station_id, sm.collected_at, sm.value, sm.metadata, st.lake_id"
)

_QUARANTINED_SQL = "COALESCE(sm.metadata -> 'is_quarantined' = 'true'::jsonb, false)"

# Membresía EFECTIVA: usuario, membresía y organización activos.
_VISIBLE_SQL = """
    (
        %(is_global_admin)s
        OR (
            l.organization_id IS NOT NULL
            AND EXISTS (
                SELECT 1
                FROM public.memberships AS m
                JOIN public.organizations AS o ON o.id = m.organization_id
                JOIN public.users AS u ON u.id = m.user_id
                WHERE m.user_id = %(user_id)s
                  AND m.organization_id = l.organization_id
                  AND m.status = 'active'
                  AND o.status = 'active'
                  AND u.status = 'active'
            )
        )
    )
"""

_LIST_FROM_WHERE = f"""
    FROM public.samples AS sm
    JOIN public.stations AS st ON st.id = sm.station_id
    JOIN public.lakes AS l ON l.id = st.lake_id
    WHERE {_VISIBLE_SQL}
      AND (%(quarantine)s::boolean IS NULL OR {_QUARANTINED_SQL} = %(quarantine)s)
      AND (%(station_id)s::uuid IS NULL OR sm.station_id = %(station_id)s::uuid)
      AND (%(lake_id)s::uuid IS NULL OR st.lake_id = %(lake_id)s::uuid)
"""


def _list_params(
    *,
    user_id: UUID | str,
    is_global_admin: bool,
    quarantine: bool | None,
    station_id: UUID | None,
    lake_id: UUID | None,
) -> dict[str, Any]:
    return {
        "user_id": str(user_id),
        "is_global_admin": is_global_admin,
        "quarantine": quarantine,
        "station_id": str(station_id) if station_id else None,
        "lake_id": str(lake_id) if lake_id else None,
    }


def count_visible_samples(connection: psycopg.Connection, **filters: Any) -> int:
    row = connection.execute(
        f"SELECT count(*) AS total {_LIST_FROM_WHERE}", _list_params(**filters)
    ).fetchone()
    return int(row["total"]) if row else 0


def list_visible_samples(
    connection: psycopg.Connection, *, limit: int, offset: int, **filters: Any
) -> list[dict[str, Any]]:
    params = {**_list_params(**filters), "limit": limit, "offset": offset}
    return connection.execute(
        f"""
        SELECT {SAMPLE_COLUMNS}
        {_LIST_FROM_WHERE}
        ORDER BY sm.collected_at DESC, sm.id DESC
        LIMIT %(limit)s OFFSET %(offset)s
        """,
        params,
    ).fetchall()


def lock_station_scope(
    connection: psycopg.Connection, station_id: UUID | str
) -> dict[str, Any] | None:
    """Estación con su lago, bloqueados contra cambios hasta el COMMIT (o `None`)."""
    return connection.execute(
        """
        SELECT st.id AS station_id, st.status AS station_status,
               l.id AS lake_id, l.status AS lake_status, l.organization_id
        FROM public.stations AS st
        JOIN public.lakes AS l ON l.id = st.lake_id
        WHERE st.id = %s
        FOR SHARE OF st, l
        """,
        (str(station_id),),
    ).fetchone()


def has_active_membership(
    connection: psycopg.Connection,
    user_id: UUID | str,
    organization_id: UUID | str,
) -> bool:
    row = connection.execute(
        """
        SELECT 1
        FROM public.memberships AS m
        JOIN public.organizations AS o ON o.id = m.organization_id
        JOIN public.users AS u ON u.id = m.user_id
        WHERE m.user_id = %s
          AND m.organization_id = %s
          AND m.status = 'active'
          AND o.status = 'active'
          AND u.status = 'active'
        """,
        (str(user_id), str(organization_id)),
    ).fetchone()
    return row is not None


def lock_photo_imports(
    connection: psycopg.Connection, import_ids: list[UUID]
) -> list[dict[str, Any]]:
    """Importaciones pedidas, bloqueadas contra borrado hasta el COMMIT."""
    return connection.execute(
        """
        SELECT id, content_type
        FROM public.imports
        WHERE id = ANY(%s::uuid[])
        FOR KEY SHARE
        """,
        ([str(import_id) for import_id in import_ids],),
    ).fetchall()


def acquire_idempotency_lock(connection: psycopg.Connection, lock_key: str) -> None:
    """Serializa las altas con la misma clave hasta el COMMIT de la transacción."""
    connection.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (lock_key,))


def find_sample_by_idempotency_key(
    connection: psycopg.Connection, *, user_id: UUID | str, idempotency_key: str
) -> dict[str, Any] | None:
    return connection.execute(
        f"""
        SELECT {SAMPLE_COLUMNS}
        FROM public.samples AS sm
        JOIN public.stations AS st ON st.id = sm.station_id
        WHERE sm.metadata ->> 'idempotency_key' = %s
          AND sm.metadata ->> 'created_by' = %s
        ORDER BY sm.collected_at, sm.id
        LIMIT 1
        """,
        (idempotency_key, str(user_id)),
    ).fetchone()


def insert_sample(
    connection: psycopg.Connection,
    *,
    station_id: UUID | str,
    collected_at: Any,
    value: float,
    metadata: dict[str, Any],
) -> dict[str, Any]:
    """Inserta la muestra; si `collected_at` es `None` usa la hora del servidor."""
    return connection.execute(
        f"""
        WITH inserted AS (
            INSERT INTO public.samples (station_id, collected_at, value, metadata)
            VALUES (%s, COALESCE(%s, now()), %s, %s)
            RETURNING id, station_id, collected_at, value, metadata
        )
        SELECT {SAMPLE_COLUMNS}
        FROM inserted AS sm
        JOIN public.stations AS st ON st.id = sm.station_id
        """,
        (str(station_id), collected_at, value, Jsonb(metadata)),
    ).fetchone()


def insert_sample_audit_event(
    connection: psycopg.Connection,
    *,
    actor_id: UUID | str,
    sample_id: UUID | str,
    organization_id: UUID | str | None,
    metadata: dict[str, Any],
) -> None:
    """Evento de alta en `public.audit_events`, dentro de la misma transacción."""
    connection.execute(
        """
        INSERT INTO public.audit_events
            (actor, action, resource_type, resource_id, organization_id, metadata)
        VALUES (%s, 'CREATE', 'sample', %s, %s, %s)
        """,
        (
            str(actor_id),
            str(sample_id),
            str(organization_id) if organization_id else None,
            Jsonb(metadata),
        ),
    )
