"""Lógica de negocio para crear y consultar trabajos científicos en PostgreSQL."""

from __future__ import annotations

from typing import Any
from uuid import UUID, uuid4

import psycopg
from fastapi import HTTPException, status

from apps.api.app.core.database import get_db_connection
from apps.api.app.domains.executions import model_executions as model
from apps.api.app.domains.executions.schemas_executions import (
    EstimationConfig,
    JobCreate,
    JobResponse,
    JobStatus,
    TrainingConfig,
)


def _try_parse_uuid(value: Any) -> UUID | None:
    if value is None:
        return None
    if isinstance(value, UUID):
        return value
    try:
        return UUID(str(value).strip())
    except (TypeError, ValueError):
        return None


def _ensure_active_membership(
    connection: psycopg.Connection,
    *,
    user_id: UUID | str,
    organization_id: UUID,
) -> None:
    if not model.has_active_organization_membership(
        connection,
        user_id=user_id,
        organization_id=organization_id,
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No tienes una membresía activa en la organización solicitada.",
        )


def _validate_version_for_execution(
    connection: psycopg.Connection,
    *,
    version_id: UUID,
    dataset_id: UUID | None,
    organization_id: UUID,
) -> None:
    version = model.get_dataset_version_in_organization(
        connection,
        version_id=version_id,
        organization_id=organization_id,
    )
    if version is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No se encontró la versión del dataset en la organización.",
        )
    if dataset_id is not None and str(version["dataset_id"]) != str(dataset_id):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="La versión no pertenece al dataset indicado.",
        )
    current_state = str(version.get("current_state") or "").upper()
    if current_state != "PUBLISHED":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Solo se permiten ejecuciones sobre versiones publicadas del dataset.",
        )


def _build_job_accepted_response(job_row: dict[str, Any]) -> JobResponse:
    job_id = UUID(str(job_row["id"]))
    return JobResponse(
        job_id=job_id,
        status=str(job_row["status"]).lower(),
        status_url=f"/api/v1/executions/{job_id}",
        message="Trabajo científico aceptado y encolado.",
    )


def _serialize_job_status(job_row: dict[str, Any]) -> JobStatus:
    config = job_row.get("config")
    config_dict = dict(config) if isinstance(config, dict) else {}
    raw_result = job_row.get("result")
    result_dict = dict(raw_result) if isinstance(raw_result, dict) else None

    traceability_evidence = (
        result_dict.get("traceability_evidence")
        if isinstance(result_dict, dict)
        and isinstance(result_dict.get("traceability_evidence"), dict)
        else None
    )
    scene_id = _try_parse_uuid(config_dict.get("scene_id"))

    return JobStatus(
        job_id=UUID(str(job_row["id"])),
        job_type=str(job_row["job_type"]).lower(),
        status=str(job_row["status"]).lower(),
        config=config_dict,
        result=result_dict,
        traceability_evidence=traceability_evidence,
        dataset_version_id=_try_parse_uuid(job_row.get("dataset_version_id")),
        model_version_id=_try_parse_uuid(job_row.get("model_version_id")),
        scene_id=scene_id,
        requested_by=_try_parse_uuid(job_row.get("requested_by")),
        error_message=job_row.get("error_message"),
        created_at=job_row["created_at"],
        started_at=job_row.get("started_at"),
        completed_at=job_row.get("completed_at"),
        updated_at=job_row.get("updated_at"),
    )


def create_execution_job_service(
    *,
    payload: JobCreate,
    user_id: UUID | str,
    organization_id: UUID,
    idempotency_key: str | None = None,
    correlation_id: str | None = None,
) -> JobResponse:
    """Valida permisos, dataset e idempotencia y encola el trabajo en `scientific.jobs`."""
    serialized_config = payload.config.model_dump(mode="json")

    with get_db_connection() as connection:
        _ensure_active_membership(
            connection,
            user_id=user_id,
            organization_id=organization_id,
        )

        dataset_version_id: UUID | None = None
        model_version_id: UUID | None = None

        if isinstance(payload.config, TrainingConfig):
            _validate_version_for_execution(
                connection,
                version_id=payload.config.version_id,
                dataset_id=payload.config.dataset_id,
                organization_id=organization_id,
            )
            dataset_version_id = payload.config.version_id
        elif isinstance(payload.config, EstimationConfig):
            if payload.config.dataset_version_id is not None:
                _validate_version_for_execution(
                    connection,
                    version_id=payload.config.dataset_version_id,
                    dataset_id=payload.config.dataset_id,
                    organization_id=organization_id,
                )
                dataset_version_id = payload.config.dataset_version_id
            model_version_id = payload.config.model_version_id or _try_parse_uuid(
                payload.config.model_id
            )

        if idempotency_key is not None:
            model.lock_execution_idempotency_scope(
                connection,
                organization_id=organization_id,
                idempotency_key=idempotency_key,
            )
            existing = model.find_job_by_idempotency_key(
                connection,
                organization_id=organization_id,
                idempotency_key=idempotency_key,
            )
            if existing is not None:
                existing_config = (
                    existing["config"]
                    if isinstance(existing.get("config"), dict)
                    else {}
                )
                if (
                    str(existing["job_type"]).lower() == payload.job_type
                    and existing_config == serialized_config
                ):
                    return _build_job_accepted_response(existing)
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="La clave de idempotencia ya fue utilizada con otra solicitud.",
                )

        job_id = uuid4()
        created = model.insert_scientific_job(
            connection,
            job_id=job_id,
            job_type=payload.job_type,
            dataset_version_id=dataset_version_id,
            model_version_id=model_version_id,
            requested_by=user_id,
            organization_id=organization_id,
            config=serialized_config,
            idempotency_key=idempotency_key,
        )
        model.insert_execution_audit_event(
            connection,
            actor_id=user_id,
            job_id=job_id,
            organization_id=organization_id,
            metadata={
                "job_type": payload.job_type,
                "dataset_version_id": (
                    str(dataset_version_id) if dataset_version_id else None
                ),
                "correlation_id": correlation_id,
            },
        )
        return _build_job_accepted_response(created)


def get_job_status_service(
    *,
    job_id: UUID,
    user_id: UUID | str,
    organization_id: UUID,
) -> JobStatus:
    """Consulta un trabajo científico validando membresía activa en su organización."""
    with get_db_connection() as connection:
        _ensure_active_membership(
            connection,
            user_id=user_id,
            organization_id=organization_id,
        )
        job = model.find_job_by_id_in_organization(
            connection,
            job_id=job_id,
            organization_id=organization_id,
        )
    if job is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No se encontró el trabajo científico.",
        )
    return _serialize_job_status(job)
