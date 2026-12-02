"""SQL del archivo de una versión de biblioteca (`library.files`).

- Una fila por versión (`version_id` es la clave). Los bytes viven en `content`
  (`bytea`, de 1 B a 1 MiB) junto a su `checksum` SHA-256 y su `size`.
- `content_type` siempre es `text/plain; charset=utf-8` (CHECK de la tabla).
- El trigger `keep_published_library_file` impide cambiar el archivo de una versión
  publicada; el servicio solo escribe en `draft` o `rejected`.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

import psycopg

STORED_CONTENT_TYPE = "text/plain; charset=utf-8"


def get_file(
    connection: psycopg.Connection, version_id: UUID | str
) -> dict[str, Any] | None:
    """Archivo de la versión con sus bytes (solo para descargarlo)."""
    return connection.execute(
        """
        SELECT version_id, filename, content_type, checksum, size, content
        FROM library.files
        WHERE version_id = %s
        """,
        (str(version_id),),
    ).fetchone()


def lock_owner_files(
    connection: psycopg.Connection,
    *,
    organization_id: UUID | str,
    owner_id: UUID | str,
) -> None:
    """Serializa hasta el COMMIT las subidas del propietario en la organización (cuota)."""
    connection.execute(
        "SELECT pg_advisory_xact_lock(hashtext(%s))",
        (f"library_files:{organization_id}:{owner_id}",),
    )


def owner_file_bytes(
    connection: psycopg.Connection,
    *,
    organization_id: UUID | str,
    owner_id: UUID | str,
    exclude_version_id: UUID | str,
) -> int:
    """Bytes de archivos del propietario en la organización, sin contar esta versión."""
    row = connection.execute(
        """
        SELECT coalesce(sum(f.size), 0) AS total
        FROM library.files AS f
        JOIN library.versions AS v ON v.id = f.version_id
        JOIN library.resources AS r ON r.id = v.resource_id
        WHERE r.organization_id = %s AND r.owner_id = %s AND f.version_id <> %s
        """,
        (str(organization_id), str(owner_id), str(exclude_version_id)),
    ).fetchone()
    return int(row["total"])


def upsert_file(
    connection: psycopg.Connection,
    *,
    version_id: UUID | str,
    filename: str,
    checksum: str,
    content: bytes,
) -> None:
    """Crea o reemplaza el archivo de la versión."""
    connection.execute(
        """
        INSERT INTO library.files (
            version_id, filename, content_type, checksum, size, content
        )
        VALUES (%s, %s, %s, %s, %s, %s)
        ON CONFLICT (version_id) DO UPDATE
        SET filename = EXCLUDED.filename,
            content_type = EXCLUDED.content_type,
            checksum = EXCLUDED.checksum,
            size = EXCLUDED.size,
            content = EXCLUDED.content
        """,
        (
            str(version_id),
            filename,
            STORED_CONTENT_TYPE,
            checksum,
            len(content),
            content,
        ),
    )


def delete_file(connection: psycopg.Connection, version_id: UUID | str) -> bool:
    """Borra el archivo de la versión; `False` si no tenía."""
    cursor = connection.execute(
        "DELETE FROM library.files WHERE version_id = %s", (str(version_id),)
    )
    return cursor.rowcount == 1


def bump_revision(connection: psycopg.Connection, version_id: UUID | str) -> None:
    """Suma 1 a la revisión: cada cambio de archivo invalida `expected_revision`."""
    connection.execute(
        "UPDATE library.versions SET revision = revision + 1 WHERE id = %s",
        (str(version_id),),
    )
