"""Lógica de negocio de adquisición satelital sobre PostgreSQL."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, time, timedelta
from typing import Any
from uuid import UUID, uuid4

from psycopg.errors import UniqueViolation

from apps.api.app.core.database import get_db_connection
from apps.api.app.domains.acquisition import model_acquisition
from apps.api.app.domains.acquisition.schemas_acquisition import (
    JOB_LIST_LIMIT,
    MAX_JOBS_PER_ACCOUNT_PER_DAY,
    MAX_PERIOD_DAYS,
    MAX_SCENES_PER_STATION,
    SANTIAGO_TZ,
    WORKER_HEARTBEAT_MAX_AGE_SECONDS,
    AcquisitionInput,
    suggested_date_window,
    today_in_santiago,
)

ACQUISITION_WRITER_ROLES = frozenset(
    {"admin", "administrador", "supervisor", "investigador"}
)

REASON_WORKER_UNAVAILABLE = (
    "El worker de adquisición satelital no está disponible en este momento."
)
REASON_FORBIDDEN_ROLE = (
    "Tu rol actual no tiene permisos para solicitar adquisición satelital."
)
REASON_DAILY_QUOTA_EXCEEDED = (
    "Has alcanzado el límite diario de solicitudes de adquisición satelital."
)


class ForbiddenAcquisitionRoleError(PermissionError):
    """El rol global del usuario no puede crear trabajos de adquisición (403)."""


class LakeNotFoundError(LookupError):
    """El lago no existe, está inactivo o su identificador no es UUID (404)."""


class WorkerUnavailableError(RuntimeError):
    """El worker satelital no tiene un latido reciente (503)."""


class IdempotencyConflictError(Exception):
    """La clave de idempotencia ya fue utilizada con otro cuerpo (409)."""


class ActiveJobConflictError(Exception):
    """Ya existe un trabajo activo o solapado para el lago (409)."""


class DailyQuotaExceededError(Exception):
    """El usuario alcanzó el máximo de 4 trabajos en el día de Santiago (429)."""


def can_request_acquisition(role: str | None) -> bool:
    """Evalúa si el rol global vigente en BD permite solicitar adquisición."""
    return str(role or "").strip().lower() in ACQUISITION_WRITER_ROLES


def parse_lake_uuid(raw_lake_id: str) -> UUID | None:
    """Convierte `lake_id` a UUID o retorna `None` si el formato es inválido."""
    try:
        return UUID(str(raw_lake_id))
    except (TypeError, ValueError):
        return None


def compute_peer_hash(lake_id: UUID, data: AcquisitionInput) -> str:
    """Huella SHA-256 canónica del destino y período solicitado."""
    canonical = json.dumps(
        {
            "end_date": data.end_date.isoformat(),
            "lake_id": str(lake_id),
            "start_date": data.start_date.isoformat(),
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def santiago_day_bounds() -> tuple[datetime, datetime]:
    """Límites UTC-aware `[inicio_hoy, inicio_mañana)` en `America/Santiago`."""
    local_today = today_in_santiago()
    start = datetime.combine(local_today, time.min, tzinfo=SANTIAGO_TZ)
    end = datetime.combine(
        local_today + timedelta(days=1), time.min, tzinfo=SANTIAGO_TZ
    )
    return start, end


def to_job_output(row: dict[str, Any]) -> dict[str, Any]:
    """Proyecta una fila de `satellite.acquisition_jobs` a `AcquisitionJobOutput`."""
    summary = row.get("summary")
    return {
        "id": row["id"],
        "lake_id": row["lake_id"],
        "start_date": row["start_date"],
        "end_date": row["end_date"],
        "status": row["status"],
        "created_at": row["created_at"],
        "finished_at": row.get("finished_at"),
        "error_code": row.get("error_code"),
        "summary": summary if isinstance(summary, dict) else None,
    }


def get_acquisition_status(*, user_id: UUID | str, role: str | None) -> dict[str, Any]:
    """Calcula disponibilidad del worker, permiso, cuota diaria y ventana sugerida."""
    window_start, window_end = santiago_day_bounds()
    with get_db_connection() as connection:
        available = model_acquisition.is_worker_alive(
            connection, WORKER_HEARTBEAT_MAX_AGE_SECONDS
        )
        jobs_today = model_acquisition.count_user_jobs_in_window(
            connection,
            user_id=user_id,
            window_start=window_start,
            window_end=window_end,
        )

    role_allowed = can_request_acquisition(role)
    has_quota = jobs_today < MAX_JOBS_PER_ACCOUNT_PER_DAY
    can_request = available and role_allowed and has_quota

    if not available:
        reason: str | None = REASON_WORKER_UNAVAILABLE
    elif not role_allowed:
        reason = REASON_FORBIDDEN_ROLE
    elif not has_quota:
        reason = REASON_DAILY_QUOTA_EXCEEDED
    else:
        reason = None

    suggested_start, suggested_end = suggested_date_window(window_start.date())
    return {
        "available": available,
        "can_request": can_request,
        "reason": reason,
        "max_period_days": MAX_PERIOD_DAYS,
        "max_scenes_per_station": MAX_SCENES_PER_STATION,
        "max_jobs_per_account_per_day": MAX_JOBS_PER_ACCOUNT_PER_DAY,
        "request_key": uuid4(),
        "suggested_start_date": suggested_start,
        "suggested_end_date": suggested_end,
    }


def enqueue_satellite_job(
    data: AcquisitionInput,
    *,
    raw_lake_id: str,
    user_id: UUID | str,
    role: str | None,
    idempotency_key: UUID,
) -> dict[str, Any]:
    """Valida reglas de negocio y encola un trabajo en `satellite.acquisition_jobs`."""
    if not can_request_acquisition(role):
        raise ForbiddenAcquisitionRoleError(str(role or ""))

    lake_uuid = parse_lake_uuid(raw_lake_id)
    if lake_uuid is None:
        raise LakeNotFoundError(raw_lake_id)

    peer_hash = compute_peer_hash(lake_uuid, data)
    window_start, window_end = santiago_day_bounds()

    with get_db_connection() as connection:
        lake = model_acquisition.get_lake_status(connection, lake_uuid, for_share=True)
        if lake is None or not lake["is_active"] or lake["status"] != "active":
            raise LakeNotFoundError(raw_lake_id)

        if not model_acquisition.is_worker_alive(
            connection, WORKER_HEARTBEAT_MAX_AGE_SECONDS
        ):
            raise WorkerUnavailableError("Worker satelital sin latido reciente.")

        model_acquisition.acquire_idempotency_lock(
            connection, user_id=user_id, idempotency_key=idempotency_key
        )
        existing = model_acquisition.find_job_by_idempotency_key(
            connection, user_id=user_id, idempotency_key=idempotency_key
        )
        if existing is not None:
            if existing["peer_hash"] != peer_hash:
                raise IdempotencyConflictError(str(idempotency_key))
            return to_job_output(existing)

        active_job = model_acquisition.find_active_job_for_lake(
            connection,
            lake_id=lake_uuid,
            start_date=data.start_date,
            end_date=data.end_date,
        )
        if active_job is not None:
            raise ActiveJobConflictError(str(lake_uuid))

        model_acquisition.acquire_user_quota_lock(connection, user_id)
        jobs_today = model_acquisition.count_user_jobs_in_window(
            connection,
            user_id=user_id,
            window_start=window_start,
            window_end=window_end,
        )
        if jobs_today >= MAX_JOBS_PER_ACCOUNT_PER_DAY:
            raise DailyQuotaExceededError(str(user_id))

        job_id = uuid4()
        try:
            inserted = model_acquisition.insert_acquisition_job(
                connection,
                job_id=job_id,
                lake_id=lake_uuid,
                user_id=user_id,
                idempotency_key=idempotency_key,
                peer_hash=peer_hash,
                start_date=data.start_date,
                end_date=data.end_date,
            )
        except UniqueViolation as exc:
            constraint = getattr(getattr(exc, "diag", None), "constraint_name", "")
            if constraint == "acquisition_jobs_requested_by_idempotency_key_key":
                raise IdempotencyConflictError(str(idempotency_key)) from None
            raise ActiveJobConflictError(str(lake_uuid)) from None

        model_acquisition.insert_acquisition_audit_event(
            connection,
            actor_id=user_id,
            job_id=job_id,
            organization_id=lake["organization_id"],
            metadata={
                "lake_id": str(lake_uuid),
                "start_date": data.start_date.isoformat(),
                "end_date": data.end_date.isoformat(),
                "idempotency_key": str(idempotency_key),
            },
        )
        return to_job_output(inserted)


def list_lake_satellite_jobs(*, raw_lake_id: str) -> list[dict[str, Any]]:
    """Lista hasta 20 trabajos del lago; devuelve `[]` si el lago no existe o está inactivo."""
    lake_uuid = parse_lake_uuid(raw_lake_id)
    if lake_uuid is None:
        return []

    with get_db_connection() as connection:
        lake = model_acquisition.get_lake_status(connection, lake_uuid)
        if lake is None or not lake["is_active"] or lake["status"] != "active":
            return []
        rows = model_acquisition.list_lake_jobs(
            connection, lake_id=lake_uuid, limit=JOB_LIST_LIMIT
        )
    return [to_job_output(row) for row in rows]
