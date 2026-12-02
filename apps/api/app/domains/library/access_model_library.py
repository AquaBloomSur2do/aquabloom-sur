"""SQL de acceso a la biblioteca (`library.*`), compartido por la línea A y B3.

La regla de visibilidad existe en dos formas que deben decir lo mismo:
- `access_service_library.can_read_version` la evalúa en Python para UNA versión;
- `VISIBLE_VERSION_SQL` la evalúa en el SQL, para filtrar listados ANTES de paginar.

Ambas reciben los mismos datos del lector (`LibraryActor.sql_params()`), y las pruebas
verifican que coincidan en cada combinación de estado, visibilidad, rol y membresía.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

import psycopg

# Predicado de visibilidad sobre `library.resources AS r` y `library.versions AS v`.
# Parámetros con nombre: `viewer_id`, `member_org_ids` y `reviewer_org_ids`.
VISIBLE_VERSION_SQL = """
(
    -- Propietario con membresía activa en la organización del recurso.
    (r.owner_id = %(viewer_id)s AND r.organization_id = ANY(%(member_org_ids)s::uuid[]))
    -- Publicada `public`: cualquier usuario autenticado.
    OR (v.status = 'published' AND v.visibility = 'public')
    -- Publicada `organization`: miembros activos de la organización.
    OR (
        v.status = 'published'
        AND v.visibility = 'organization'
        AND r.organization_id = ANY(%(member_org_ids)s::uuid[])
    )
    -- Sin publicar: miembros activos con rol de revisión en esa organización.
    -- Una publicada `private` NO entra aquí: solo la ve su propietario.
    OR (v.status <> 'published' AND r.organization_id = ANY(%(reviewer_org_ids)s::uuid[]))
)
"""

_VERSION_ACCESS_COLUMNS = """
    v.id AS version_id, v.resource_id, v.status, v.visibility,
    r.organization_id, r.owner_id
"""


def get_version_access(
    connection: psycopg.Connection, version_id: UUID | str
) -> dict[str, Any] | None:
    """Datos de acceso de una versión: organización, propietario, estado y visibilidad."""
    return connection.execute(
        f"""
        SELECT {_VERSION_ACCESS_COLUMNS}
        FROM library.versions AS v
        JOIN library.resources AS r ON r.id = v.resource_id
        WHERE v.id = %s
        """,
        (str(version_id),),
    ).fetchone()


def is_version_visible(
    connection: psycopg.Connection,
    version_id: UUID | str,
    params: dict[str, Any],
) -> bool:
    """Evalúa `VISIBLE_VERSION_SQL` para una versión concreta (misma regla que el listado)."""
    row = connection.execute(
        f"""
        SELECT {VISIBLE_VERSION_SQL} AS visible
        FROM library.versions AS v
        JOIN library.resources AS r ON r.id = v.resource_id
        WHERE v.id = %(version_id)s
        """,
        {**params, "version_id": str(version_id)},
    ).fetchone()
    return bool(row and row["visible"])
