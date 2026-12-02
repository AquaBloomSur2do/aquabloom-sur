"""SQL de revisión, aprobación y estados de datasets (PostgreSQL, sin Supabase).

Tablas: `dataset.datasets`, `dataset.versions`, `dataset.memberships`,
`dataset.decisions` y `dataset.training_manifests`. Los estados se guardan en
MAYÚSCULAS en `state` y `status` (las dos columnas tienen CHECK en mayúsculas).

Todas las funciones reciben la conexión de la transacción del servicio.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any
from uuid import UUID

import psycopg

from apps.api.app.core.database import Jsonb

# Estado vigente: `state` es la columna nueva (puede ser NULL en filas viejas).
_CURRENT_STATE_SQL = "upper(COALESCE(v.state, v.status, 'DRAFT'))"

_VERSION_COLUMNS = """
    v.id, v.dataset_id, v.version_number, v.state, v.status, v.created_by,
    v.created_at, v.published_at
"""


# --- Listado de revisión (paginado por niveles) ---------------------------------------


def list_reader_organizations(
    connection: psycopg.Connection,
    user_id: UUID | str,
    roles: set[str],
    *,
    limit: int,
    offset: int,
) -> list[UUID]:
    """Organizaciones con membresía EFECTIVA y rol de lectura (`limit` filas)."""
    rows = connection.execute(
        """
        SELECT m.organization_id
        FROM public.memberships AS m
        JOIN public.organizations AS o ON o.id = m.organization_id
        JOIN public.users AS u ON u.id = m.user_id
        WHERE m.user_id = %s
          AND m.status = 'active'
          AND o.status = 'active'
          AND u.status = 'active'
          AND lower(m.role) = ANY(%s)
        ORDER BY m.organization_id
        LIMIT %s OFFSET %s
        """,
        (str(user_id), sorted(roles), limit, offset),
    ).fetchall()
    return [row["organization_id"] for row in rows]


def list_datasets(
    connection: psycopg.Connection,
    organization_ids: list[UUID],
    *,
    limit: int,
    offset: int,
) -> list[dict[str, Any]]:
    return connection.execute(
        """
        SELECT d.id, d.organization_id, d.name, d.description, d.created_at
        FROM dataset.datasets AS d
        WHERE d.organization_id = ANY(%s::uuid[])
        ORDER BY d.created_at DESC, d.id
        LIMIT %s OFFSET %s
        """,
        ([str(org) for org in organization_ids], limit, offset),
    ).fetchall()


def list_versions(
    connection: psycopg.Connection,
    dataset_ids: list[UUID],
    *,
    limit: int,
    offset: int,
) -> list[dict[str, Any]]:
    return connection.execute(
        """
        SELECT v.id, v.dataset_id, v.version_number, v.state, v.status, v.created_at
        FROM dataset.versions AS v
        WHERE v.dataset_id = ANY(%s::uuid[])
        ORDER BY v.created_at DESC, v.id
        LIMIT %s OFFSET %s
        """,
        ([str(item) for item in dataset_ids], limit, offset),
    ).fetchall()


def list_scene_memberships(
    connection: psycopg.Connection,
    version_ids: list[UUID],
    *,
    limit: int,
    offset: int,
) -> list[dict[str, Any]]:
    return connection.execute(
        """
        SELECT m.id, m.version_id, m.scene_provider, m.scene_external_id, m.added_at
        FROM dataset.memberships AS m
        WHERE m.version_id = ANY(%s::uuid[])
        ORDER BY m.added_at, m.id
        LIMIT %s OFFSET %s
        """,
        ([str(item) for item in version_ids], limit, offset),
    ).fetchall()


def list_decisions(
    connection: psycopg.Connection,
    membership_ids: list[UUID],
    *,
    limit: int,
    offset: int,
) -> list[dict[str, Any]]:
    return connection.execute(
        """
        SELECT d.id, d.membership_id, d.decision, d.reason, d.decided_by, d.decided_at
        FROM dataset.decisions AS d
        WHERE d.membership_id = ANY(%s::uuid[])
        ORDER BY d.decided_at DESC, d.id
        LIMIT %s OFFSET %s
        """,
        ([str(item) for item in membership_ids], limit, offset),
    ).fetchall()


# --- Versiones ------------------------------------------------------------------------


def lock_version(
    connection: psycopg.Connection, version_id: UUID | str
) -> dict[str, Any] | None:
    """Versión con su organización y estado vigente, bloqueada hasta el COMMIT."""
    return connection.execute(
        f"""
        SELECT {_VERSION_COLUMNS}, {_CURRENT_STATE_SQL} AS current_state,
               d.organization_id
        FROM dataset.versions AS v
        JOIN dataset.datasets AS d ON d.id = v.dataset_id
        WHERE v.id = %s
        FOR UPDATE OF v
        """,
        (str(version_id),),
    ).fetchone()


def update_version_state(
    connection: psycopg.Connection, version_id: UUID | str, new_state: str
) -> dict[str, Any]:
    """Escribe el estado en `state` y `status`; al publicar fija `published_at`."""
    return connection.execute(
        f"""
        UPDATE dataset.versions AS v
        SET state = %(state)s::text,
            status = %(state)s::text,
            published_at = CASE
                WHEN %(state)s::text = 'PUBLISHED' THEN COALESCE(v.published_at, now())
                ELSE v.published_at
            END
        WHERE v.id = %(id)s
        RETURNING {_VERSION_COLUMNS}
        """,
        {"state": new_state, "id": str(version_id)},
    ).fetchone()


# --- Decisiones -----------------------------------------------------------------------


def get_membership_scope(
    connection: psycopg.Connection, membership_id: UUID | str
) -> dict[str, Any] | None:
    """Escena de la versión + versión + organización (versión con `FOR SHARE`).

    El bloqueo compartido impide que la versión se publique o archive mientras se
    registra la decisión (la transición toma `FOR UPDATE` sobre la misma fila).
    """
    return connection.execute(
        f"""
        SELECT m.id AS membership_id, v.id AS version_id, v.version_number,
               v.dataset_id, d.organization_id, {_CURRENT_STATE_SQL} AS current_state
        FROM dataset.memberships AS m
        JOIN dataset.versions AS v ON v.id = m.version_id
        JOIN dataset.datasets AS d ON d.id = v.dataset_id
        WHERE m.id = %s
        FOR SHARE OF v
        """,
        (str(membership_id),),
    ).fetchone()


def insert_decision(
    connection: psycopg.Connection,
    *,
    membership_id: UUID | str,
    decision: str,
    reason: str,
    decided_by: UUID | str,
) -> dict[str, Any]:
    return connection.execute(
        """
        INSERT INTO dataset.decisions (membership_id, decision, reason, decided_by)
        VALUES (%s, %s, %s, %s)
        RETURNING id, membership_id, decision, reason, decided_by, decided_at
        """,
        (str(membership_id), decision, reason, str(decided_by)),
    ).fetchone()


def get_review_summary(
    connection: psycopg.Connection, version_id: UUID | str
) -> dict[str, int]:
    """Escenas de la versión: total, sin decisión y con ÚLTIMA decisión `accepted`."""
    return connection.execute(
        """
        SELECT count(*) AS total,
               count(*) FILTER (WHERE last_decision.decision IS NULL) AS undecided,
               count(*) FILTER (WHERE last_decision.decision = 'accepted') AS accepted
        FROM dataset.memberships AS m
        LEFT JOIN LATERAL (
            SELECT d.decision
            FROM dataset.decisions AS d
            WHERE d.membership_id = m.id
            ORDER BY d.decided_at DESC, d.id DESC
            LIMIT 1
        ) AS last_decision ON true
        WHERE m.version_id = %s
        """,
        (str(version_id),),
    ).fetchone()


# --- Candidatos -----------------------------------------------------------------------


def find_organization_scenes(
    connection: psycopg.Connection,
    scene_ids: list[UUID],
    organization_id: UUID | str,
) -> list[dict[str, Any]]:
    """Escenas pedidas que pertenecen a lagos ACTIVOS de la organización."""
    return connection.execute(
        """
        SELECT s.id, COALESCE(NULLIF(trim(s.provider), ''), 'Sentinel-2') AS provider,
               s.scene_identifier
        FROM satellite.scenes AS s
        JOIN public.lakes AS l ON l.id = s.lake_id
        WHERE s.id = ANY(%s::uuid[])
          AND l.organization_id = %s
          AND l.status = 'active'
        """,
        ([str(item) for item in scene_ids], str(organization_id)),
    ).fetchall()


def insert_scene_memberships(
    connection: psycopg.Connection,
    version_id: UUID | str,
    scenes: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Agrega las escenas a la versión; las que ya estaban se omiten (sin error)."""
    if not scenes:
        return []
    return connection.execute(
        """
        INSERT INTO dataset.memberships (version_id, scene_provider, scene_external_id)
        SELECT %s, item.provider, item.scene_identifier
        FROM unnest(%s::text[], %s::text[]) AS item(provider, scene_identifier)
        ON CONFLICT (version_id, scene_provider, scene_external_id) DO NOTHING
        RETURNING id, version_id, scene_provider, scene_external_id, added_at
        """,
        (
            str(version_id),
            [scene["provider"] for scene in scenes],
            [scene["scene_identifier"] for scene in scenes],
        ),
    ).fetchall()


# --- Manifiesto y CSV de entrenamiento -------------------------------------------------


def get_training_manifest(
    connection: psycopg.Connection, version_id: UUID | str
) -> dict[str, Any] | None:
    return connection.execute(
        """
        SELECT id, version_id, storage_path, checksum, variables
        FROM dataset.training_manifests
        WHERE version_id = %s
        """,
        (str(version_id),),
    ).fetchone()


def insert_training_manifest(
    connection: psycopg.Connection,
    *,
    version_id: UUID | str,
    storage_path: str,
    checksum: str,
    variables: list[str],
    sources: list[str],
) -> dict[str, Any]:
    return connection.execute(
        """
        INSERT INTO dataset.training_manifests
            (version_id, storage_path, checksum, variables, sources)
        VALUES (%s, %s, %s, %s, %s)
        RETURNING id, version_id, storage_path, checksum, variables
        """,
        (str(version_id), storage_path, checksum, variables, sources),
    ).fetchone()


# Filas del CSV: escenas de la versión cuya ÚLTIMA decisión es `accepted`, cruzadas con
# escenas satelitales de lagos de la MISMA organización, sus observaciones NDCI y las
# muestras in situ (no en cuarentena y con concentración) de esas observaciones.
_TRAINING_ROWS_SQL = """
    SELECT s.acquisition_date, o.index_value AS ndci, sm.value AS chlorophyll_a,
           m.scene_provider, m.scene_external_id
    FROM dataset.memberships AS m
    JOIN LATERAL (
        SELECT dd.decision
        FROM dataset.decisions AS dd
        WHERE dd.membership_id = m.id
        ORDER BY dd.decided_at DESC, dd.id DESC
        LIMIT 1
    ) AS last_decision ON last_decision.decision = 'accepted'
    JOIN satellite.scenes AS s
      ON s.scene_identifier = m.scene_external_id
     AND lower(COALESCE(s.provider, '')) = lower(m.scene_provider)
    JOIN public.lakes AS l ON l.id = s.lake_id AND l.organization_id = %(org)s
    JOIN satellite.spectral_observations AS o
      ON o.scene_id = s.id AND upper(o.spectral_index) = %(index)s
    JOIN public.samples AS sm ON sm.id = o.sample_id
    JOIN public.stations AS st ON st.id = sm.station_id AND st.lake_id = l.id
    WHERE m.version_id = %(version)s
      AND sm.value IS NOT NULL
      AND NOT COALESCE(sm.metadata -> 'is_quarantined' = 'true'::jsonb, false)
    ORDER BY s.acquisition_date, o.id
"""


def iter_training_rows(
    connection: psycopg.Connection,
    *,
    version_id: UUID | str,
    organization_id: UUID | str,
    spectral_index: str,
    batch_size: int = 1000,
) -> Iterator[dict[str, Any]]:
    """Recorre las filas del CSV con un cursor del servidor (nunca todas en memoria)."""
    with connection.cursor(name=f"training_rows_{UUID(str(version_id)).hex}") as cursor:
        cursor.itersize = batch_size
        cursor.execute(
            _TRAINING_ROWS_SQL,
            {
                "version": str(version_id),
                "org": str(organization_id),
                "index": spectral_index.upper(),
            },
        )
        yield from cursor


# --- Auditoría ------------------------------------------------------------------------


def insert_audit_event(
    connection: psycopg.Connection,
    *,
    actor: UUID | str,
    action: str,
    dataset_id: UUID | str,
    organization_id: UUID | str,
    metadata: dict[str, Any],
) -> None:
    """Evento en `public.audit_events` dentro de la MISMA transacción."""
    connection.execute(
        """
        INSERT INTO public.audit_events
            (actor, action, resource_type, resource_id, organization_id, metadata)
        VALUES (%s, %s, 'dataset', %s, %s, %s)
        """,
        (str(actor), action, str(dataset_id), str(organization_id), Jsonb(metadata)),
    )
