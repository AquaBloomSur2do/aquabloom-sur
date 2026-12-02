"""Consultas SQL parametrizadas para `scientific.jobs` y membresías."""

from __future__ import annotations

from typing import Any
from uuid import UUID

import psycopg

from apps.api.app.core.database import Jsonb

JOB_COLUMNS = """
    id,
    job_type,
    status,
    dataset_version_id,
    model_version_id,
    requested_by,
    organization_id,
    config,
    idempotency_key,
    result,
    result_metadata,
    error_message,
    created_at,
    started_at,
    completed_at,
    updated_at
"""


def has_active_organization_membership(
    connection: psycopg.Connection,
    *,
    user_id: UUID | str,
    organization_id: UUID | str,
) -> bool:
    """Verifica membresía efectiva (usuario, membresía y organización activos)."""
    row = connection.execute(
        """
        SELECT 1
        FROM public.memberships AS m
        JOIN public.organizations AS o ON o.id = m.organization_id
        JOIN public.users AS u ON u.id = m.user_id
        WHERE m.user_id = %s
          AND m.organization_id = %s
          AND u.status = 'active'
          AND m.status = 'active'
          AND o.status = 'active'
        LIMIT 1
        """,
        (str(user_id), str(organization_id)),
    ).fetchone()
    return row is not None


def get_dataset_version_in_organization(
    connection: psycopg.Connection,
    *,
    version_id: UUID,
    organization_id: UUID,
) -> dict[str, Any] | None:
    """Obtiene una versión de dataset perteneciente a la organización indicada."""
    return connection.execute(
        """
        SELECT v.id,
               v.dataset_id,
               v.status,
               COALESCE(v.state::text, v.status) AS current_state,
               d.organization_id
        FROM dataset.versions AS v
        JOIN dataset.datasets AS d ON d.id = v.dataset_id
        WHERE v.id = %s
          AND d.organization_id = %s
        LIMIT 1
        """,
        (str(version_id), str(organization_id)),
    ).fetchone()


def lock_execution_idempotency_scope(
    connection: psycopg.Connection,
    *,
    organization_id: UUID,
    idempotency_key: str,
) -> None:
    """Serializa solicitudes concurrentes con la misma clave en la organización."""
    connection.execute(
        "SELECT pg_advisory_xact_lock(hashtext('scientific_jobs'), hashtext(%s))",
        (f"{organization_id}:{idempotency_key}",),
    )


def find_job_by_idempotency_key(
    connection: psycopg.Connection,
    *,
    organization_id: UUID,
    idempotency_key: str,
) -> dict[str, Any] | None:
    """Busca un trabajo previo por `(organization_id, idempotency_key)`."""
    return connection.execute(
        f"""
        SELECT {JOB_COLUMNS}
        FROM scientific.jobs
        WHERE organization_id = %s
          AND idempotency_key = %s
        LIMIT 1
        """,
        (str(organization_id), idempotency_key),
    ).fetchone()


def find_job_by_id_in_organization(
    connection: psycopg.Connection,
    *,
    job_id: UUID,
    organization_id: UUID,
) -> dict[str, Any] | None:
    """Obtiene un trabajo científico dentro de la organización solicitante."""
    return connection.execute(
        f"""
        SELECT {JOB_COLUMNS}
        FROM scientific.jobs
        WHERE id = %s
          AND organization_id = %s
        LIMIT 1
        """,
        (str(job_id), str(organization_id)),
    ).fetchone()


def insert_scientific_job(
    connection: psycopg.Connection,
    *,
    job_id: UUID,
    job_type: str,
    dataset_version_id: UUID | None,
    model_version_id: UUID | None,
    requested_by: UUID | str,
    organization_id: UUID,
    config: dict[str, Any],
    idempotency_key: str | None,
) -> dict[str, Any]:
    """Inserta un trabajo con `status = 'queued'` en `scientific.jobs`."""
    return connection.execute(
        f"""
        INSERT INTO scientific.jobs (
            id,
            job_type,
            status,
            dataset_version_id,
            model_version_id,
            requested_by,
            organization_id,
            config,
            idempotency_key
        )
        VALUES (%s, %s, 'queued', %s, %s, %s, %s, %s, %s)
        RETURNING {JOB_COLUMNS}
        """,
        (
            str(job_id),
            job_type,
            str(dataset_version_id) if dataset_version_id is not None else None,
            str(model_version_id) if model_version_id is not None else None,
            str(requested_by),
            str(organization_id),
            Jsonb(config),
            idempotency_key,
        ),
    ).fetchone()


def insert_execution_audit_event(
    connection: psycopg.Connection,
    *,
    actor_id: UUID | str,
    job_id: UUID,
    organization_id: UUID,
    metadata: dict[str, Any],
) -> None:
    """Registra la creación del trabajo científico en `public.audit_events`."""
    connection.execute(
        """
        INSERT INTO public.audit_events (
            actor, action, resource_type, resource_id, organization_id, metadata
        )
        VALUES (%s, 'CREATE', 'scientific_job', %s, %s, %s)
        """,
        (
            str(actor_id),
            str(job_id),
            str(organization_id),
            Jsonb(metadata),
        ),
    )
