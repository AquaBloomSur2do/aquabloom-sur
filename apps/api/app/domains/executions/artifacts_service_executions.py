"""Reglas del artefacto de modelo de un trabajo `training` (Ticket B2, AQU-495).

- `register_artifact`: recibe la subida ya volcada por `file_storage.stage_import`
  (por bloques, SHA-256 al vuelo, 400/413) y la publica en `STORAGE_ROOT` con
  `file_storage.save_stream`. Un artefacto por trabajo: mismos bytes → se reutiliza
  (200); bytes distintos → `ArtifactChecksumConflictError` (409). Solo trabajos
  `training` (otro tipo → 409). Si algo falla después de escribir, el archivo se borra.
- `get_artifact`: metadatos para un miembro activo de la organización del trabajo.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, BinaryIO
from uuid import UUID

from apps.api.app.core import file_storage
from apps.api.app.core.database import get_db_connection
from apps.api.app.domains.executions import artifacts_model_executions as model
from apps.api.app.domains.executions import model_executions
from apps.api.app.domains.ingestion.domain_ingestion import sanitize_upload_filename

ARTIFACTS_STORAGE_PREFIX = "model-artifacts"
TRAINING_JOB_TYPE = "training"
DEFAULT_CONTENT_TYPE = "application/octet-stream"


class ArtifactJobNotFoundError(LookupError):
    """El trabajo no existe (o no es de la organización consultada)."""


class ArtifactNotFoundError(LookupError):
    """El trabajo existe pero todavía no tiene artefacto."""


class ArtifactJobTypeError(ValueError):
    """El trabajo no es de entrenamiento: no admite artefacto de modelo."""


class ArtifactChecksumConflictError(ValueError):
    """El trabajo ya tiene un artefacto con otro contenido."""


class ArtifactForbiddenError(PermissionError):
    """Sin membresía activa en la organización indicada."""


@dataclass(frozen=True, slots=True)
class ArtifactResult:
    record: dict[str, Any]
    created: bool


def _ensure_training(job: dict[str, Any] | None) -> None:
    if job is None:
        raise ArtifactJobNotFoundError
    if str(job["job_type"]).lower() != TRAINING_JOB_TYPE:
        raise ArtifactJobTypeError


def _reuse_or_conflict(existing: dict[str, Any], checksum: str) -> ArtifactResult:
    if existing["checksum"] != checksum:
        raise ArtifactChecksumConflictError
    return ArtifactResult(record=existing, created=False)


def register_artifact(
    job_id: UUID,
    staged_file: BinaryIO,
    *,
    checksum: str,
    file_size: int,
    raw_filename: str | None,
    content_type: str | None,
) -> ArtifactResult:
    """Guarda (o reutiliza) el artefacto de un trabajo `training`."""
    # Validación barata antes de escribir el archivo definitivo.
    with get_db_connection() as connection:
        _ensure_training(model.get_job(connection, job_id))
        existing = model.get_artifact_by_job(connection, job_id)
    if existing is not None:
        return _reuse_or_conflict(existing, checksum)

    stored = file_storage.save_stream(staged_file, prefix=ARTIFACTS_STORAGE_PREFIX)
    try:
        if stored.sha256 != checksum or stored.size != file_size:
            raise file_storage.StorageIntegrityError(stored.storage_path)
        with get_db_connection() as connection:
            # Se vuelve a validar con el trabajo bloqueado: serializa subidas simultáneas.
            _ensure_training(model.get_job(connection, job_id, for_update=True))
            created = model.insert_artifact(
                connection,
                job_id=job_id,
                filename=sanitize_upload_filename(raw_filename),
                content_type=(content_type or "").strip() or DEFAULT_CONTENT_TYPE,
                file_size=file_size,
                checksum=checksum,
                storage_path=stored.storage_path,
            )
            winner = (
                None
                if created is not None
                else model.get_artifact_by_job(connection, job_id)
            )
    except BaseException:
        file_storage.delete_file(stored.storage_path)
        raise

    if created is not None:
        return ArtifactResult(record=created, created=True)
    # Otra subida guardó el artefacto primero: este archivo sobra.
    file_storage.delete_file(stored.storage_path)
    if winner is None:
        raise RuntimeError("El artefacto concurrente no quedó registrado.")
    return _reuse_or_conflict(winner, checksum)


def get_artifact(
    job_id: UUID, *, user_id: UUID | str, organization_id: UUID
) -> dict[str, Any]:
    """Metadatos del artefacto si el usuario es miembro activo de la organización."""
    with get_db_connection() as connection:
        if not model_executions.has_active_organization_membership(
            connection, user_id=user_id, organization_id=organization_id
        ):
            raise ArtifactForbiddenError
        job = model.get_job_in_organization(
            connection, job_id=job_id, organization_id=organization_id
        )
        _ensure_training(job)
        artifact = model.get_artifact_by_job(connection, job_id)
    if artifact is None:
        raise ArtifactNotFoundError
    return artifact
