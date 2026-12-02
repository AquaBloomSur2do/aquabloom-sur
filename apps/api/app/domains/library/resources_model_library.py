"""SQL de recursos de biblioteca (`library.resources`, `library.versions`, `library.audit`).

- Los ids de `library.*` no tienen valor por defecto: los genera el servicio (`uuid4`).
- `resources.selected_version_id` y `published_version_id` apuntan a una versión del
  MISMO recurso con FK `DEFERRABLE INITIALLY DEFERRED`: el recurso y su primera versión
  se insertan en la misma transacción y la FK se comprueba en el COMMIT.
- Nunca se lee `library.files.content` (hasta 1 MiB): la salida solo usa sus metadatos.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

import psycopg

from apps.api.app.domains.library.access_model_library import VISIBLE_VERSION_SQL

_VERSION_OUTPUT_COLUMNS = """
    v.title, v.author, v.resource_type, v.license, v.source_url, v.lake_id,
    v.visibility, v.description, v.id, v.resource_id, v.number, v.revision, v.status,
    r.organization_id, r.owner_id, r.selected_version_id, r.published_version_id,
    v.created_by, v.created_at, v.published_by, v.published_at,
    f.filename AS file_filename, f.content_type AS file_content_type,
    f.checksum AS file_checksum, f.size AS file_size
"""

_VERSION_OUTPUT_FROM = """
    FROM library.versions AS v
    JOIN library.resources AS r ON r.id = v.resource_id
    LEFT JOIN library.files AS f ON f.version_id = v.id
"""


def get_available_lake(
    connection: psycopg.Connection, lake_id: UUID | str
) -> dict[str, Any] | None:
    """Lago activo, bloqueado contra cambios de estado hasta el COMMIT."""
    return connection.execute(
        "SELECT id FROM public.lakes WHERE id = %s AND status = 'active' FOR SHARE",
        (str(lake_id),),
    ).fetchone()


def lock_owner_resources(
    connection: psycopg.Connection, *, organization_id: UUID, owner_id: UUID
) -> None:
    """Serializa las altas del mismo autor en la misma organización (límite de recursos)."""
    connection.execute(
        "SELECT pg_advisory_xact_lock(hashtext(%s))",
        (f"library:resources:{organization_id}:{owner_id}",),
    )


def count_owner_resources(
    connection: psycopg.Connection, *, organization_id: UUID, owner_id: UUID
) -> int:
    row = connection.execute(
        """
        SELECT count(*) AS total
        FROM library.resources
        WHERE organization_id = %s AND owner_id = %s
        """,
        (str(organization_id), str(owner_id)),
    ).fetchone()
    return int(row["total"])


def insert_resource(
    connection: psycopg.Connection,
    *,
    resource_id: UUID,
    organization_id: UUID,
    owner_id: UUID,
    selected_version_id: UUID,
) -> None:
    connection.execute(
        """
        INSERT INTO library.resources (id, organization_id, owner_id, selected_version_id)
        VALUES (%s, %s, %s, %s)
        """,
        (
            str(resource_id),
            str(organization_id),
            str(owner_id),
            str(selected_version_id),
        ),
    )


def insert_version(
    connection: psycopg.Connection,
    *,
    version_id: UUID,
    resource_id: UUID,
    number: int,
    fields: dict[str, Any],
    created_by: UUID,
) -> None:
    """Versión en `draft`, revisión 1."""
    connection.execute(
        """
        INSERT INTO library.versions (
            id, resource_id, number, revision, status, title, author, resource_type,
            license, source_url, lake_id, visibility, description, created_by
        )
        VALUES (%s, %s, %s, 1, 'draft', %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            str(version_id),
            str(resource_id),
            number,
            fields["title"],
            fields["author"],
            fields["resource_type"],
            fields["license"],
            fields["source_url"],
            str(fields["lake_id"]),
            fields["visibility"],
            fields["description"],
            str(created_by),
        ),
    )


def insert_audit_event(
    connection: psycopg.Connection,
    *,
    organization_id: UUID,
    resource_id: UUID,
    version_id: UUID,
    actor_id: UUID,
    action: str,
    correlation_id: UUID,
    event_id: UUID,
) -> None:
    connection.execute(
        """
        INSERT INTO library.audit (
            id, organization_id, resource_id, version_id, actor_id, action, correlation_id
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        """,
        (
            str(event_id),
            str(organization_id),
            str(resource_id),
            str(version_id),
            str(actor_id),
            action,
            str(correlation_id),
        ),
    )


def get_version_output(
    connection: psycopg.Connection, version_id: UUID | str
) -> dict[str, Any] | None:
    return connection.execute(
        f"SELECT {_VERSION_OUTPUT_COLUMNS} {_VERSION_OUTPUT_FROM} WHERE v.id = %s",
        (str(version_id),),
    ).fetchone()


def get_resource_pointers(
    connection: psycopg.Connection, resource_id: UUID | str
) -> dict[str, Any] | None:
    return connection.execute(
        """
        SELECT id, organization_id, owner_id, selected_version_id, published_version_id
        FROM library.resources
        WHERE id = %s
        """,
        (str(resource_id),),
    ).fetchone()


# Por recurso, la versión que entrega el listado: la seleccionada si es visible y, si no,
# la publicada visible. La visibilidad se filtra ANTES de elegir y de paginar.
_CHOSEN_VERSIONS_CTE = f"""
WITH candidates AS (
    SELECT r.id AS resource_id, v.id AS version_id, r.created_at AS resource_created_at,
           (v.id = r.selected_version_id) AS is_selected
    FROM library.resources AS r
    JOIN library.versions AS v
      ON v.resource_id = r.id
     AND v.id IN (r.selected_version_id, r.published_version_id)
    WHERE {VISIBLE_VERSION_SQL}
),
chosen AS (
    SELECT DISTINCT ON (c.resource_id)
           c.resource_id, c.version_id, c.resource_created_at
    FROM candidates AS c
    ORDER BY c.resource_id, c.is_selected DESC
)
"""

_LAKE_FILTER = "(%(lake_id)s::uuid IS NULL OR v.lake_id = %(lake_id)s::uuid)"


def count_visible_resources(
    connection: psycopg.Connection, params: dict[str, Any]
) -> int:
    row = connection.execute(
        f"""
        {_CHOSEN_VERSIONS_CTE}
        SELECT count(*) AS total
        FROM chosen AS ch
        JOIN library.versions AS v ON v.id = ch.version_id
        WHERE {_LAKE_FILTER}
        """,
        params,
    ).fetchone()
    return int(row["total"])


def list_visible_resources(
    connection: psycopg.Connection, params: dict[str, Any]
) -> list[dict[str, Any]]:
    """Página de versiones visibles, del recurso más nuevo al más antiguo."""
    return connection.execute(
        f"""
        {_CHOSEN_VERSIONS_CTE}
        SELECT {_VERSION_OUTPUT_COLUMNS}
        FROM chosen AS ch
        JOIN library.versions AS v ON v.id = ch.version_id
        JOIN library.resources AS r ON r.id = v.resource_id
        LEFT JOIN library.files AS f ON f.version_id = v.id
        WHERE {_LAKE_FILTER}
        ORDER BY ch.resource_created_at DESC, ch.resource_id DESC
        LIMIT %(limit)s OFFSET %(offset)s
        """,
        params,
    ).fetchall()
