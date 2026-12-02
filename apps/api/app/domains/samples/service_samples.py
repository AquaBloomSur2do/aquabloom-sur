"""Reglas de negocio de muestras in situ (registrar y listar).

Ámbito: la muestra hereda el de su estación → lago → `lakes.organization_id`, con
la misma regla que observaciones:
- Lago con organización: membresía EFECTIVA (usuario, membresía y organización
  activos). El rol global no concede acceso a organizaciones ajenas.
- Lago con `organization_id` NULL: solo el administrador global.

Alta (`POST /api/v1/samples`), todo en UNA transacción:
1. `X-Idempotency-Key` (opcional) se procesa con un advisory lock por usuario y
   clave. La huella del cuerpo se calcula con el cuerpo TAL COMO LLEGÓ (si faltó
   `collected_at`, la huella lleva `null`, no la hora del servidor).
2. Estación (404) → ámbito (403) → estación/lago activos (422) → fotos (422).
3. `INSERT` en `public.samples` + evento en `public.audit_events`.

Fotos: `public.imports` no tiene dueño ni organización, así que solo se puede
validar que la importación exista y sea `image/jpeg` o `image/png`.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC
from typing import Any
from uuid import UUID

from apps.api.app.core.database import get_db_connection
from apps.api.app.domains.samples import model_samples
from apps.api.app.domains.samples.schemas_samples import (
    SERVER_METADATA_KEYS,
    SampleCreate,
)

SAMPLE_WRITER_ROLES = frozenset(
    {"admin", "administrador", "supervisor", "investigador"}
)
PHOTO_CONTENT_TYPES = frozenset({"image/jpeg", "image/png"})
ACTIVE_STATUS = "active"


class StationNotFoundError(LookupError):
    """La estación no existe (404)."""


class SampleScopeError(PermissionError):
    """Sin membresía efectiva en la organización del lago, o lago sin organización
    para un usuario que no es administrador global (403)."""


class InactiveStationError(ValueError):
    """La estación o su lago no están activos (422)."""


class InvalidPhotoError(ValueError):
    """Alguna foto no existe en `public.imports` o no es JPEG/PNG (422)."""


class IdempotencyConflictError(Exception):
    """La clave de idempotencia ya se usó con otro cuerpo (409)."""


@dataclass(frozen=True, slots=True)
class SampleResult:
    sample: dict[str, Any]
    created: bool


def can_write_samples(role: str | None) -> bool:
    return str(role or "").strip().lower() in SAMPLE_WRITER_ROLES


def request_fingerprint(data: SampleCreate) -> str:
    """SHA-256 del cuerpo tal como lo envió el cliente (JSON canónico)."""
    payload = data.model_dump(mode="json")
    canonical = json.dumps(
        payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _normalized_content_type(raw: str | None) -> str:
    return str(raw or "").split(";", 1)[0].strip().lower()


def _photo_ids_from_metadata(metadata: dict[str, Any]) -> list[str]:
    """IDs de fotos válidos guardados en `metadata` (ignora datos viejos mal formados)."""
    raw = metadata.get("photo_import_ids")
    if not isinstance(raw, list):
        return []
    photo_ids: list[str] = []
    for item in raw:
        try:
            photo_ids.append(str(UUID(str(item))))
        except (TypeError, ValueError):
            continue
    return photo_ids


def to_sample_response(row: dict[str, Any]) -> dict[str, Any]:
    """Fila de `public.samples` → `SampleResponse` (nombres de la OpenAPI candidata)."""
    metadata = row.get("metadata") if isinstance(row.get("metadata"), dict) else {}
    quarantine_reason = metadata.get("quarantine_reason")
    return {
        "id": row["id"],
        "station_id": row["station_id"],
        "sample_datetime_utc": row["collected_at"].astimezone(UTC),
        "chlorophyll_a_ug_l": row["value"],
        "is_quarantined": metadata.get("is_quarantined") is True,
        "quarantine_reason": (
            quarantine_reason if isinstance(quarantine_reason, str) else None
        ),
        "photo_import_ids": _photo_ids_from_metadata(metadata),
        "metadata": {
            key: value
            for key, value in metadata.items()
            if key not in SERVER_METADATA_KEYS
        },
    }


def _ensure_scope(
    connection: Any,
    station: dict[str, Any],
    *,
    user_id: UUID | str,
    is_global_admin: bool,
) -> None:
    organization_id = station["organization_id"]
    if organization_id is None:
        if not is_global_admin:
            raise SampleScopeError(str(station["station_id"]))
        return
    if not model_samples.has_active_membership(connection, user_id, organization_id):
        raise SampleScopeError(str(station["station_id"]))


def _ensure_photos(connection: Any, photo_ids: list[UUID]) -> None:
    if not photo_ids:
        return
    rows = model_samples.lock_photo_imports(connection, photo_ids)
    valid = {
        str(row["id"])
        for row in rows
        if _normalized_content_type(row["content_type"]) in PHOTO_CONTENT_TYPES
    }
    missing = [str(photo_id) for photo_id in photo_ids if str(photo_id) not in valid]
    if missing:
        raise InvalidPhotoError(missing)


def create_sample(
    data: SampleCreate,
    *,
    user_id: UUID | str,
    is_global_admin: bool,
    idempotency_key: str | None = None,
) -> SampleResult:
    """Registra la muestra (o devuelve la existente de la misma clave) en UNA transacción."""
    fingerprint = request_fingerprint(data) if idempotency_key else None
    with get_db_connection() as connection:
        if idempotency_key:
            model_samples.acquire_idempotency_lock(
                connection, f"samples:{user_id}:{idempotency_key}"
            )
            existing = model_samples.find_sample_by_idempotency_key(
                connection, user_id=user_id, idempotency_key=idempotency_key
            )
            if existing is not None:
                stored = (existing.get("metadata") or {}).get("idempotency_fingerprint")
                if stored != fingerprint:
                    raise IdempotencyConflictError(idempotency_key)
                return SampleResult(sample=to_sample_response(existing), created=False)

        station = model_samples.lock_station_scope(connection, data.station_id)
        if station is None:
            raise StationNotFoundError(str(data.station_id))
        _ensure_scope(
            connection, station, user_id=user_id, is_global_admin=is_global_admin
        )
        if (
            station["station_status"] != ACTIVE_STATUS
            or station["lake_status"] != ACTIVE_STATUS
        ):
            raise InactiveStationError(str(data.station_id))
        _ensure_photos(connection, data.photo_import_ids)

        photo_ids = [str(photo_id) for photo_id in data.photo_import_ids]
        metadata: dict[str, Any] = {
            **data.metadata,
            "created_by": str(user_id),
            "photo_import_ids": photo_ids,
        }
        if idempotency_key:
            metadata["idempotency_key"] = idempotency_key
            metadata["idempotency_fingerprint"] = fingerprint

        row = model_samples.insert_sample(
            connection,
            station_id=data.station_id,
            collected_at=data.collected_at,
            value=data.chlorophyll_a_ug_l,
            metadata=metadata,
        )
        # Auditoría sin copiar `metadata` completa (puede traer notas largas).
        model_samples.insert_sample_audit_event(
            connection,
            actor_id=user_id,
            sample_id=row["id"],
            organization_id=station["organization_id"],
            metadata={
                "station_id": str(station["station_id"]),
                "lake_id": str(station["lake_id"]),
                "photo_count": len(photo_ids),
            },
        )
    return SampleResult(sample=to_sample_response(row), created=True)


def list_samples(
    *,
    user_id: UUID | str,
    is_global_admin: bool,
    quarantine: bool | None,
    station_id: UUID | None,
    lake_id: UUID | None,
    page: int,
    page_size: int,
) -> dict[str, Any]:
    """Muestras visibles para el usuario, filtradas en SQL ANTES de paginar."""
    filters = {
        "user_id": user_id,
        "is_global_admin": is_global_admin,
        "quarantine": quarantine,
        "station_id": station_id,
        "lake_id": lake_id,
    }
    offset = (page - 1) * page_size
    with get_db_connection() as connection:
        total = model_samples.count_visible_samples(connection, **filters)
        # Una página fuera de rango no consulta filas (y evita desbordar el OFFSET).
        rows = (
            model_samples.list_visible_samples(
                connection, limit=page_size, offset=offset, **filters
            )
            if offset < total
            else []
        )
    return {
        "items": [to_sample_response(row) for row in rows],
        "total": total,
        "page": page,
        "page_size": page_size,
    }
