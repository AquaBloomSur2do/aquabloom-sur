"""SQL de importaciones (`public.imports`) e insumos preparados (`public.prepared_inputs`).

- `imports.checksum` (SHA-256) e `imports.idempotency_key` son UNIQUE: el alta usa
  `ON CONFLICT (checksum) DO NOTHING RETURNING`, de modo que dos subidas simultáneas
  de los mismos bytes terminan en UN solo registro.
- `prepared_inputs.source_key` es UNIQUE y `original_import_id` es FK a `imports`.
- `metadata` es `jsonb`: se escribe con `Jsonb(dict)`.
- `storage_path` nunca sale en las respuestas.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

import psycopg

from apps.api.app.core.database import Jsonb
from supabase import Client

IMPORT_IDEMPOTENCY_KEY_CONSTRAINT = "imports_idempotency_key_key"
PREPARED_SOURCE_KEY_CONSTRAINT = "prepared_inputs_source_key_key"

_IMPORT_COLUMNS = (
    "id, filename, content_type, checksum, file_size, idempotency_key, status, "
    "created_at"
)
_PREPARED_COLUMNS = "id, original_import_id, source_key, metadata, created_at"


def get_import_by_idempotency_key(
    connection: psycopg.Connection, idempotency_key: str
) -> dict[str, Any] | None:
    return connection.execute(
        f"SELECT {_IMPORT_COLUMNS} FROM public.imports WHERE idempotency_key = %s",
        (idempotency_key,),
    ).fetchone()


def get_import_by_checksum(
    connection: psycopg.Connection, checksum: str
) -> dict[str, Any] | None:
    return connection.execute(
        f"SELECT {_IMPORT_COLUMNS} FROM public.imports WHERE checksum = %s",
        (checksum,),
    ).fetchone()


def insert_import(
    connection: psycopg.Connection,
    *,
    filename: str,
    content_type: str | None,
    checksum: str,
    file_size: int,
    idempotency_key: str | None,
    storage_path: str,
) -> dict[str, Any] | None:
    """Inserta la importación; devuelve `None` si ya existe otra con el mismo checksum."""
    return connection.execute(
        f"""
        INSERT INTO public.imports
            (filename, content_type, checksum, file_size, idempotency_key,
             storage_path, status)
        VALUES (%s, %s, %s, %s, %s, %s, 'pending')
        ON CONFLICT (checksum) DO NOTHING
        RETURNING {_IMPORT_COLUMNS}
        """,
        (
            filename,
            content_type,
            checksum,
            file_size,
            idempotency_key,
            storage_path,
        ),
    ).fetchone()


def import_exists(connection: psycopg.Connection, import_id: UUID | str) -> bool:
    """Existencia de la importación, bloqueándola contra borrado hasta el COMMIT."""
    row = connection.execute(
        "SELECT 1 FROM public.imports WHERE id = %s FOR KEY SHARE",
        (str(import_id),),
    ).fetchone()
    return row is not None


def insert_prepared_input(
    connection: psycopg.Connection,
    *,
    original_import_id: UUID | str,
    source_key: str,
    metadata: dict[str, Any],
) -> dict[str, Any]:
    return connection.execute(
        f"""
        INSERT INTO public.prepared_inputs (original_import_id, source_key, metadata)
        VALUES (%s, %s, %s)
        RETURNING {_PREPARED_COLUMNS}
        """,
        (str(original_import_id), source_key, Jsonb(metadata)),
    ).fetchone()


def query_samples_from_db(
    client: Client,
    *,
    quarantine: bool | None,
    offset: int,
    limit: int,
) -> tuple[list[dict[str, Any]], int]:
    query = client.table("samples").select("*", count="exact")
    if quarantine is not None:
        query = query.eq("is_quarantined", quarantine)
    query = query.range(offset, limit)
    response = query.execute()
    return (
        response.data or [],
        response.count if response.count is not None else 0,
    )
