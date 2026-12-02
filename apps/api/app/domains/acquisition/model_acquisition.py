"""Consultas SQL para adquisición satelital (`satellite.acquisition_*`)."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any
from uuid import UUID

import psycopg

from apps.api.app.core.database import Jsonb

JOB_COLUMNS = (
    "id, lake_id, start_date, end_date, status, "
    "created_at, finished_at, error_code, summary"
)


def is_worker_alive(connection: psycopg.Connection, max_age_seconds: int) -> bool:
    """Verifica si el worker singleton (`id = 1`) tiene latido dentro del umbral."""
    row = connection.execute(
        """
        SELECT (heartbeat_at >= now() - make_interval(secs => %s)) AS is_alive
        FROM satellite.acquisition_worker
        WHERE id = 1
        """,
        (max_age_seconds,),
    ).fetchone()
    return bool(row and row["is_alive"])


def count_user_jobs_in_window(
    connection: psycopg.Connection,
    *,
    user_id: UUID | str,
    window_start: datetime,
    window_end: datetime,
) -> int:
    """Cuenta trabajos creados por `user_id` dentro del día local de Santiago."""
    row = connection.execute(
        """
        SELECT count(*) AS total
        FROM satellite.acquisition_jobs
        WHERE requested_by = %s
          AND created_at >= %s
          AND created_at < %s
        """,
        (str(user_id), window_start, window_end),
    ).fetchone()
    return int(row["total"]) if row else 0


def get_lake_status(
    connection: psycopg.Connection,
    lake_id: UUID | str,
    *,
    for_share: bool = False,
) -> dict[str, Any] | None:
    """Obtiene el lago y su estado activo (con `FOR SHARE` opcional)."""
    lock_clause = " FOR SHARE" if for_share else ""
    return connection.execute(
        f"""
        SELECT id, status, is_active, organization_id
        FROM public.lakes
        WHERE id = %s{lock_clause}
        """,
        (str(lake_id),),
    ).fetchone()


def acquire_idempotency_lock(
    connection: psycopg.Connection,
    *,
    user_id: UUID | str,
    idempotency_key: UUID | str,
) -> None:
    """Serializa solicitudes con la misma clave de idempotencia del usuario."""
    connection.execute(
        "SELECT pg_advisory_xact_lock(hashtext(%s))",
        (f"acquisition:idem:{user_id}:{idempotency_key}",),
    )


def acquire_user_quota_lock(
    connection: psycopg.Connection, user_id: UUID | str
) -> None:
    """Serializa la evaluación de cuota diaria por usuario hasta el COMMIT."""
    connection.execute(
        "SELECT pg_advisory_xact_lock(hashtext(%s))",
        (f"acquisition:quota:{user_id}",),
    )


def find_job_by_idempotency_key(
    connection: psycopg.Connection,
    *,
    user_id: UUID | str,
    idempotency_key: UUID | str,
) -> dict[str, Any] | None:
    """Busca un trabajo previo del usuario con la misma `idempotency_key`."""
    return connection.execute(
        f"""
        SELECT {JOB_COLUMNS}, peer_hash
        FROM satellite.acquisition_jobs
        WHERE requested_by = %s
          AND idempotency_key = %s
        LIMIT 1
        """,
        (str(user_id), str(idempotency_key)),
    ).fetchone()


def find_active_job_for_lake(
    connection: psycopg.Connection,
    *,
    lake_id: UUID | str,
    start_date: date,
    end_date: date,
) -> dict[str, Any] | None:
    """Busca trabajos `queued` o `running` en el lago (solapados o activos)."""
    return connection.execute(
        """
        SELECT id, start_date, end_date, status,
               (start_date <= %s AND end_date >= %s) AS overlaps_period
        FROM satellite.acquisition_jobs
        WHERE lake_id = %s
          AND status IN ('queued', 'running')
        LIMIT 1
        """,
        (end_date, start_date, str(lake_id)),
    ).fetchone()


def insert_acquisition_job(
    connection: psycopg.Connection,
    *,
    job_id: UUID,
    lake_id: UUID,
    user_id: UUID | str,
    idempotency_key: UUID,
    peer_hash: str,
    start_date: date,
    end_date: date,
) -> dict[str, Any]:
    """Inserta un trabajo con `status = 'queued'` y retorna sus columnas públicas."""
    return connection.execute(
        f"""
        INSERT INTO satellite.acquisition_jobs (
            id, lake_id, requested_by, idempotency_key,
            peer_hash, start_date, end_date, status
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, 'queued')
        RETURNING {JOB_COLUMNS}
        """,
        (
            str(job_id),
            str(lake_id),
            str(user_id),
            str(idempotency_key),
            peer_hash,
            start_date,
            end_date,
        ),
    ).fetchone()


def insert_acquisition_audit_event(
    connection: psycopg.Connection,
    *,
    actor_id: UUID | str,
    job_id: UUID,
    organization_id: UUID | str | None,
    metadata: dict[str, Any],
) -> None:
    """Registra el encolado del trabajo en `public.audit_events`."""
    connection.execute(
        """
        INSERT INTO public.audit_events (
            actor, action, resource_type, resource_id, organization_id, metadata
        )
        VALUES (%s, 'CREATE', 'satellite_acquisition_job', %s, %s, %s)
        """,
        (
            str(actor_id),
            str(job_id),
            str(organization_id) if organization_id else None,
            Jsonb(metadata),
        ),
    )


def list_lake_jobs(
    connection: psycopg.Connection,
    *,
    lake_id: UUID,
    limit: int,
) -> list[dict[str, Any]]:
    """Lista los últimos trabajos del lago ordenados de más reciente a más antiguo."""
    return connection.execute(
        f"""
        SELECT {JOB_COLUMNS}
        FROM satellite.acquisition_jobs
        WHERE lake_id = %s
        ORDER BY created_at DESC, id DESC
        LIMIT %s
        """,
        (str(lake_id), limit),
    ).fetchall()
