"""Reglas de importación de archivos e insumos preparados (PostgreSQL + disco).

Importación (`POST /api/v1/imports`), contrato `ENDPOINTS_API.md`:
- Busca primero por `X-Idempotency-Key` y luego por checksum. Mismos bytes: devuelve
  la importación existente (200). Clave ya usada con otros bytes: 409. Nueva: 201.
- El archivo se guarda en disco ANTES del `INSERT` (`core/file_storage.py`). Si el
  `INSERT` falla o pierde la carrera contra otra subida de los mismos bytes, se borra
  SOLO el archivo que creó esta operación: cada operación tiene su propio
  `storage_path`, así que nunca se toca el de otra importación con el mismo checksum.

Las funciones son síncronas (disco + psycopg): el controlador las llama con
`run_in_threadpool`. Si la base cae, el handler global responde 503.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, BinaryIO

import psycopg

from apps.api.app.core import file_storage
from apps.api.app.core.database import get_db_connection
from apps.api.app.domains.ingestion import model_ingestion
from apps.api.app.domains.ingestion.domain_ingestion import (
    sanitize_upload_filename,
    verify_idempotency_checksum_match,
)
from apps.api.app.domains.ingestion.model_ingestion import query_samples_from_db
from apps.api.app.domains.ingestion.schemas_ingestion import (
    PreparedInputCreate,
    SampleListResponse,
)

IMPORTS_STORAGE_PREFIX = "imports"


class IdempotencyConflictError(Exception):
    """La clave de idempotencia ya está registrada con otros bytes (409)."""


class ImportNotFoundError(LookupError):
    """No existe la importación original del insumo (404)."""


class SourceKeyConflictError(Exception):
    """Ya existe un insumo preparado con esa `source_key` (409)."""


@dataclass(frozen=True, slots=True)
class ImportResult:
    record: dict[str, Any]
    created: bool


def _constraint_name(exc: psycopg.Error) -> str | None:
    return exc.diag.constraint_name if exc.diag else None


def find_existing_import(
    *, idempotency_key: str | None, checksum: str
) -> dict[str, Any] | None:
    """Importación reutilizable: primero por clave y luego por checksum."""
    with get_db_connection() as connection:
        if idempotency_key:
            record = model_ingestion.get_import_by_idempotency_key(
                connection, idempotency_key
            )
            if record is not None:
                if not verify_idempotency_checksum_match(record, checksum):
                    raise IdempotencyConflictError(idempotency_key)
                return record
        return model_ingestion.get_import_by_checksum(connection, checksum)


def register_import(
    staged_file: BinaryIO,
    *,
    checksum: str,
    file_size: int,
    raw_filename: str | None,
    content_type: str | None,
    idempotency_key: str | None,
) -> ImportResult:
    """Reutiliza o registra la importación de un archivo ya volcado a un temporal."""
    existing = find_existing_import(idempotency_key=idempotency_key, checksum=checksum)
    if existing is not None:
        return ImportResult(record=existing, created=False)

    stored = file_storage.save_stream(staged_file, prefix=IMPORTS_STORAGE_PREFIX)
    try:
        if stored.sha256 != checksum or stored.size != file_size:
            raise file_storage.StorageIntegrityError(stored.storage_path)
        with get_db_connection() as connection:
            created = model_ingestion.insert_import(
                connection,
                filename=sanitize_upload_filename(raw_filename),
                content_type=content_type,
                checksum=checksum,
                file_size=file_size,
                idempotency_key=idempotency_key,
                storage_path=stored.storage_path,
            )
    except psycopg.errors.UniqueViolation as exc:
        # Otra subida simultánea registró la misma clave primero.
        file_storage.delete_file(stored.storage_path)
        if _constraint_name(exc) != model_ingestion.IMPORT_IDEMPOTENCY_KEY_CONSTRAINT:
            raise
        winner = find_existing_import(
            idempotency_key=idempotency_key, checksum=checksum
        )
        if winner is None:
            raise
        return ImportResult(record=winner, created=False)
    except BaseException:
        file_storage.delete_file(stored.storage_path)
        raise

    if created is not None:
        return ImportResult(record=created, created=True)

    # Perdió la carrera por el checksum: los bytes ya quedaron registrados por otra
    # operación, que conserva su propio archivo.
    file_storage.delete_file(stored.storage_path)
    winner = find_existing_import(idempotency_key=idempotency_key, checksum=checksum)
    if winner is None:
        raise RuntimeError("La importación concurrente no quedó registrada.")
    return ImportResult(record=winner, created=False)


def register_prepared_input(prepared_input: PreparedInputCreate) -> dict[str, Any]:
    """Valida la importación original e inserta el insumo, en UNA transacción."""
    try:
        with get_db_connection() as connection:
            if not model_ingestion.import_exists(
                connection, prepared_input.original_import_id
            ):
                raise ImportNotFoundError(str(prepared_input.original_import_id))
            return model_ingestion.insert_prepared_input(
                connection,
                original_import_id=prepared_input.original_import_id,
                source_key=prepared_input.source_key,
                metadata=prepared_input.metadata,
            )
    except psycopg.errors.UniqueViolation as exc:
        if _constraint_name(exc) == model_ingestion.PREPARED_SOURCE_KEY_CONSTRAINT:
            raise SourceKeyConflictError(prepared_input.source_key) from None
        raise
    except psycopg.errors.ForeignKeyViolation:
        raise ImportNotFoundError(str(prepared_input.original_import_id)) from None


def list_samples_service(
    client, *, quarantine: bool | None, page: int, page_size: int
) -> SampleListResponse:
    offset = (page - 1) * page_size
    limit = offset + page_size - 1
    items, total = query_samples_from_db(
        client, quarantine=quarantine, offset=offset, limit=limit
    )
    return SampleListResponse(
        items=items,
        total=total,
        page=page,
        page_size=page_size,
    )
