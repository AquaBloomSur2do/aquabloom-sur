"""SQL del manifiesto de una versión de dataset (PostgreSQL, sin Supabase).

Todo se lee filtrando por la versión pedida (nunca de forma global):
- **Versión:** `dataset.versions` unida a `dataset.datasets` (dueña: organización).
- **Fuentes:** escenas de la versión (`dataset.memberships`), cruzadas con
  `satellite.scenes` SOLO de lagos de la misma organización del dataset.
- **Observaciones:** `satellite.spectral_observations` de esas escenas.
- **Registros:** muestras (`public.samples`) referenciadas por esas observaciones.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

import psycopg


def get_version_scope(
    connection: psycopg.Connection, dataset_id: UUID | str, version_id: UUID | str
) -> dict[str, Any] | None:
    """Versión del dataset con su número y la organización dueña (o `None`)."""
    return connection.execute(
        """
        SELECT v.id AS version_id, v.version_number, d.id AS dataset_id,
               d.organization_id
        FROM dataset.versions AS v
        JOIN dataset.datasets AS d ON d.id = v.dataset_id
        WHERE v.id = %s AND v.dataset_id = %s
        """,
        (str(version_id), str(dataset_id)),
    ).fetchone()


def has_active_membership(
    connection: psycopg.Connection,
    user_id: UUID | str,
    organization_id: UUID | str,
) -> bool:
    """Membresía EFECTIVA: usuario, membresía y organización activos."""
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


# Escena de la versión ↔ escena satelital del MISMO ámbito organizacional.
_VERSION_SCENES_SQL = """
    SELECT m.id AS membership_id, m.scene_provider, m.scene_external_id,
           s.id AS scene_id, s.provider, s.scene_identifier, s.acquisition_date,
           COALESCE(s.metadata -> 'is_experimental' = 'true'::jsonb, false)
               AS is_experimental,
           COALESCE(s.metadata -> 'is_synthetic' = 'true'::jsonb, false)
               AS is_synthetic
    FROM dataset.memberships AS m
    LEFT JOIN LATERAL (
        SELECT sc.*
        FROM satellite.scenes AS sc
        JOIN public.lakes AS l ON l.id = sc.lake_id
        WHERE sc.scene_identifier = m.scene_external_id
          AND lower(COALESCE(sc.provider, '')) = lower(m.scene_provider)
          AND l.organization_id IS NOT DISTINCT FROM %(organization_id)s::uuid
        ORDER BY sc.id
        LIMIT 1
    ) AS s ON true
    WHERE m.version_id = %(version_id)s
"""


def list_version_sources(
    connection: psycopg.Connection,
    *,
    version_id: UUID | str,
    organization_id: UUID | str | None,
) -> list[dict[str, Any]]:
    return connection.execute(
        _VERSION_SCENES_SQL + " ORDER BY m.scene_provider, m.scene_external_id, m.id",
        {
            "version_id": str(version_id),
            "organization_id": str(organization_id) if organization_id else None,
        },
    ).fetchall()


def list_scene_observations(
    connection: psycopg.Connection, scene_ids: list[str]
) -> list[dict[str, Any]]:
    if not scene_ids:
        return []
    return connection.execute(
        """
        SELECT o.id, o.scene_id, o.sample_id, o.bands, o.spectral_index,
               o.index_value, o.unit, o.quality
        FROM satellite.spectral_observations AS o
        WHERE o.scene_id = ANY(%s::uuid[])
        ORDER BY o.id
        """,
        (scene_ids,),
    ).fetchall()


def list_observed_samples(
    connection: psycopg.Connection, sample_ids: list[str]
) -> list[dict[str, Any]]:
    if not sample_ids:
        return []
    return connection.execute(
        """
        SELECT sm.id, sm.station_id, sm.collected_at, sm.value
        FROM public.samples AS sm
        WHERE sm.id = ANY(%s::uuid[])
        ORDER BY sm.id
        """,
        (sample_ids,),
    ).fetchall()
