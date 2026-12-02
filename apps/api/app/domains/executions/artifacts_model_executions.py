"""SQL de `public.model_artifacts` y del trabajo dueño en `scientific.jobs`.

`model_artifacts.training_job_id` es UNIQUE: hay a lo más un artefacto por trabajo.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

import psycopg

ARTIFACT_COLUMNS = """
    id,
    training_job_id AS job_id,
    filename,
    content_type,
    file_size,
    checksum,
    storage_path,
    created_at
"""


def get_job(
    connection: psycopg.Connection, job_id: UUID, *, for_update: bool = False
) -> dict[str, Any] | None:
    """Trabajo (`id`, `job_type`, `organization_id`); con `for_update` lo bloquea."""
    lock = "FOR UPDATE" if for_update else ""
    return connection.execute(
        f"""
        SELECT id, job_type, organization_id
        FROM scientific.jobs
        WHERE id = %s
        {lock}
        """,
        (str(job_id),),
    ).fetchone()


def get_job_in_organization(
    connection: psycopg.Connection, *, job_id: UUID, organization_id: UUID
) -> dict[str, Any] | None:
    """Trabajo solo si pertenece a la organización indicada."""
    return connection.execute(
        """
        SELECT id, job_type, organization_id
        FROM scientific.jobs
        WHERE id = %s AND organization_id = %s
        """,
        (str(job_id), str(organization_id)),
    ).fetchone()


def get_artifact_by_job(
    connection: psycopg.Connection, job_id: UUID
) -> dict[str, Any] | None:
    return connection.execute(
        f"""
        SELECT {ARTIFACT_COLUMNS}
        FROM public.model_artifacts
        WHERE training_job_id = %s
        """,
        (str(job_id),),
    ).fetchone()


def insert_artifact(
    connection: psycopg.Connection,
    *,
    job_id: UUID,
    filename: str,
    content_type: str,
    file_size: int,
    checksum: str,
    storage_path: str,
) -> dict[str, Any] | None:
    """Inserta el artefacto; `None` si el trabajo ya tenía uno (carrera perdida)."""
    return connection.execute(
        f"""
        INSERT INTO public.model_artifacts
            (training_job_id, filename, content_type, file_size, checksum, storage_path)
        VALUES (%s, %s, %s, %s, %s, %s)
        ON CONFLICT (training_job_id) DO NOTHING
        RETURNING {ARTIFACT_COLUMNS}
        """,
        (str(job_id), filename, content_type, file_size, checksum, storage_path),
    ).fetchone()
