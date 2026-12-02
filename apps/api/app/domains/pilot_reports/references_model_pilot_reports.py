"""SQL para comprobar que las referencias de un informe piloto siguen existiendo.

- `result`: la estimación en `scientific.backprop_estimates`.
- `model`: un artefacto de `public.model_artifacts` (B2) o, si no, el modelo de
  `scientific.backprop_models` del que B3 tomó la estimación.
- `job`: el trabajo en `scientific.jobs`.

Cada función devuelve `None` cuando la fila no existe o no pertenece a la organización
del informe; el servicio trata ambos casos como referencia no disponible.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

import psycopg


def estimate_exists(connection: psycopg.Connection, estimate_id: UUID) -> bool:
    row = connection.execute(
        "SELECT 1 FROM scientific.backprop_estimates WHERE id = %s",
        (str(estimate_id),),
    ).fetchone()
    return row is not None


def get_model_artifact(
    connection: psycopg.Connection, *, artifact_id: UUID, organization_id: UUID
) -> dict[str, Any] | None:
    """Artefacto de modelo cuyo trabajo de entrenamiento es de la organización."""
    return connection.execute(
        """
        SELECT a.id, a.training_job_id AS job_id
        FROM public.model_artifacts AS a
        JOIN scientific.jobs AS j ON j.id = a.training_job_id
        WHERE a.id = %s AND j.organization_id = %s
        """,
        (str(artifact_id), str(organization_id)),
    ).fetchone()


def get_backprop_model(
    connection: psycopg.Connection, model_id: UUID
) -> dict[str, Any] | None:
    """Modelo de estimación histórica (`id`, `version`)."""
    return connection.execute(
        "SELECT id, version FROM scientific.backprop_models WHERE id = %s",
        (str(model_id),),
    ).fetchone()


def get_job(
    connection: psycopg.Connection, *, job_id: UUID, organization_id: UUID
) -> dict[str, Any] | None:
    """Trabajo científico de la organización del informe."""
    return connection.execute(
        """
        SELECT id, job_type, status
        FROM scientific.jobs
        WHERE id = %s AND organization_id = %s
        """,
        (str(job_id), str(organization_id)),
    ).fetchone()
