"""Consultas SQL para archivos y manifiestos de entrenamiento (PostgreSQL)."""

from __future__ import annotations

from typing import Any
from uuid import UUID

import psycopg

_CURRENT_STATE_SQL = "upper(COALESCE(v.state, v.status, 'DRAFT'))"


def get_version_with_dataset(
    connection: psycopg.Connection, version_id: UUID | str
) -> dict[str, Any] | None:
    return connection.execute(
        f"""
        SELECT v.id,
               v.dataset_id,
               {_CURRENT_STATE_SQL} AS current_state,
               d.organization_id
        FROM dataset.versions AS v
        JOIN dataset.datasets AS d ON d.id = v.dataset_id
        WHERE v.id = %s
        """,
        (str(version_id),),
    ).fetchone()


def get_training_manifest_by_version(
    connection: psycopg.Connection, version_id: UUID | str
) -> dict[str, Any] | None:
    return connection.execute(
        """
        SELECT id, version_id, storage_path, checksum, variables, sources
        FROM dataset.training_manifests
        WHERE version_id = %s
        LIMIT 1
        """,
        (str(version_id),),
    ).fetchone()


def get_running_training_job_manifest(
    connection: psycopg.Connection, job_id: UUID | str
) -> dict[str, Any] | None:
    """Devuelve versión y manifiesto si el job es training/running y la versión es
    PUBLISHED de la misma organización."""
    return connection.execute(
        f"""
        SELECT j.id AS job_id,
               v.id AS version_id,
               m.id AS manifest_id,
               m.storage_path,
               m.checksum,
               m.variables,
               m.sources
        FROM scientific.jobs AS j
        JOIN dataset.versions AS v ON v.id = j.dataset_version_id
        JOIN dataset.datasets AS d ON d.id = v.dataset_id
        JOIN dataset.training_manifests AS m ON m.version_id = v.id
        WHERE j.id = %s
          AND j.job_type = 'training'
          AND j.status = 'running'
          AND j.organization_id IS NOT NULL
          AND d.organization_id = j.organization_id
          AND {_CURRENT_STATE_SQL} = 'PUBLISHED'
        LIMIT 1
        """,
        (str(job_id),),
    ).fetchone()
