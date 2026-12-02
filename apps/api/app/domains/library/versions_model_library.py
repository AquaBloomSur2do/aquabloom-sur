"""SQL de versiones de recursos de biblioteca (`library.resources`, `library.versions`).

Reutiliza `VISIBLE_VERSION_SQL` de `access_model_library.py` y las inserciones/consultas
compartidas de `resources_model_library.py`. Nunca lee `library.files.content`.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

import psycopg

from apps.api.app.domains.library.access_model_library import VISIBLE_VERSION_SQL

_VERSION_LIST_COLUMNS = """
    v.title, v.author, v.resource_type, v.license, v.source_url, v.lake_id,
    v.visibility, v.description, v.id, v.resource_id, v.number, v.revision, v.status,
    r.organization_id, r.owner_id, r.selected_version_id, r.published_version_id,
    v.created_by, v.created_at, v.published_by, v.published_at,
    f.filename AS file_filename, f.content_type AS file_content_type,
    f.checksum AS file_checksum, f.size AS file_size
"""


def list_visible_versions(
    connection: psycopg.Connection,
    *,
    resource_id: UUID,
    params: dict[str, Any],
) -> list[dict[str, Any]]:
    """Versiones visibles del recurso ordenadas por `number DESC`."""
    return connection.execute(
        f"""
        SELECT {_VERSION_LIST_COLUMNS}
        FROM library.versions AS v
        JOIN library.resources AS r ON r.id = v.resource_id
        LEFT JOIN library.files AS f ON f.version_id = v.id
        WHERE v.resource_id = %(resource_id)s
          AND {VISIBLE_VERSION_SQL}
        ORDER BY v.number DESC
        """,
        {**params, "resource_id": str(resource_id)},
    ).fetchall()


def lock_resource(
    connection: psycopg.Connection, resource_id: UUID
) -> dict[str, Any] | None:
    """Bloquea el recurso con `FOR UPDATE` para serializar la creación de versiones."""
    return connection.execute(
        """
        SELECT id, organization_id, owner_id, selected_version_id, published_version_id
        FROM library.resources
        WHERE id = %s
        FOR UPDATE
        """,
        (str(resource_id),),
    ).fetchone()


def has_visible_version(
    connection: psycopg.Connection,
    *,
    resource_id: UUID,
    params: dict[str, Any],
) -> bool:
    """Indica si el recurso tiene al menos una versión visible según `VISIBLE_VERSION_SQL`."""
    row = connection.execute(
        f"""
        SELECT EXISTS (
            SELECT 1
            FROM library.versions AS v
            JOIN library.resources AS r ON r.id = v.resource_id
            WHERE v.resource_id = %(resource_id)s
              AND {VISIBLE_VERSION_SQL}
        ) AS visible
        """,
        {**params, "resource_id": str(resource_id)},
    ).fetchone()
    return bool(row and row["visible"])


def get_version_stats(
    connection: psycopg.Connection, resource_id: UUID
) -> tuple[int, int]:
    """Total de versiones y máximo `number` del recurso (bajo `FOR UPDATE` del recurso)."""
    row = connection.execute(
        """
        SELECT count(*) AS total, coalesce(max(number), 0) AS max_number
        FROM library.versions
        WHERE resource_id = %s
        """,
        (str(resource_id),),
    ).fetchone()
    return int(row["total"]), int(row["max_number"])


def set_selected_version(
    connection: psycopg.Connection, *, resource_id: UUID, version_id: UUID
) -> None:
    """Actualiza `resources.selected_version_id` a la versión recién creada."""
    connection.execute(
        """
        UPDATE library.resources
        SET selected_version_id = %s
        WHERE id = %s
        """,
        (str(version_id), str(resource_id)),
    )


def lock_version_for_update(
    connection: psycopg.Connection, *, resource_id: UUID, version_id: UUID
) -> dict[str, Any] | None:
    """Toma la versión del recurso con `FOR UPDATE OF v` junto a datos del recurso."""
    return connection.execute(
        """
        SELECT v.id, v.resource_id, v.status, v.visibility, v.revision,
               r.organization_id, r.owner_id
        FROM library.versions AS v
        JOIN library.resources AS r ON r.id = v.resource_id
        WHERE v.id = %s AND v.resource_id = %s
        FOR UPDATE OF v
        """,
        (str(version_id), str(resource_id)),
    ).fetchone()


def update_version_fields(
    connection: psycopg.Connection,
    *,
    resource_id: UUID,
    version_id: UUID,
    fields: dict[str, Any],
) -> int:
    """Actualiza la ficha de una versión editable y suma 1 a `revision`."""
    cursor = connection.execute(
        """
        UPDATE library.versions
        SET title = %s,
            author = %s,
            resource_type = %s,
            license = %s,
            source_url = %s,
            lake_id = %s,
            visibility = %s,
            description = %s,
            revision = revision + 1
        WHERE id = %s
          AND resource_id = %s
          AND status IN ('draft', 'rejected')
        """,
        (
            fields["title"],
            fields["author"],
            fields["resource_type"],
            fields["license"],
            fields["source_url"],
            str(fields["lake_id"]),
            fields["visibility"],
            fields["description"],
            str(version_id),
            str(resource_id),
        ),
    )
    return cursor.rowcount
