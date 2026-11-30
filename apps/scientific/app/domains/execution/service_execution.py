import asyncio
import logging
import os
import time
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from fastapi import BackgroundTasks, HTTPException, status
from postgrest.exceptions import APIError
from pydantic import ValidationError

from apps.scientific.app.core.config import settings
from apps.scientific.app.core.correlation import resolve_correlation_id
from apps.scientific.app.core.database import supabase
from apps.scientific.app.domains.execution.domain_execution import (
    PROCESSING_REVISION_MISSING_LIMITATION,
    JobLimitExceededError,
    PilotReportConflictError,
    build_completed_update_payload,
    build_failure_update_payload,
    build_job_accepted_response,
    build_pilot_report,
    build_pilot_report_method,
    build_pilot_report_results,
    build_running_update_payload,
    build_timeout_error_message,
    build_training_limitations,
    calculate_baseline,
    execute_point_inference,
    format_exception_error_message,
    format_limit_exceeded_error_message,
    job_matches_request,
    parse_training_csv,
    prepare_pilot_report_persistence_payload,
    resolve_job_timeout,
    split_training_validation,
    validate_and_normalize_inference_points,
    validate_fixture_version_reference,
    verify_and_deserialize_model_artifact,
)
from apps.scientific.app.domains.execution.model_artifacts import (
    ARTIFACT_URL_DEFAULT_TTL_SECONDS,
    create_model_artifact_signed_url,
)
from apps.scientific.app.domains.execution.model_execution import (
    download_model_artifact_from_storage,
    fetch_dataset_provenance,
    fetch_training_file,
    find_pilot_report_by_id_in_db,
    find_pilot_report_by_job_in_db,
    find_scientific_job_in_db,
    get_dataset_version_for_training,
    get_registered_model_artifact_ref,
    get_training_origin_for_estimation,
    has_active_organization_membership,
    insert_scientific_job_in_db,
    list_pilot_reports_in_db,
    update_scientific_job_in_db,
    upsert_pilot_report_in_db,
)
from apps.scientific.app.domains.execution.schemas_execution import (
    DatasetProvenanceInfo,
    EstimationConfig,
    JobCreate,
    PilotReportSaveRequest,
    ReproducibilityMetadata,
    TrainingConfig,
    TrainingPartitionMetadata,
    normalize_processing_revision,
)

logger = logging.getLogger(__name__)
JOB_TIMEOUT_SECONDS = settings.job_timeout_seconds
TRAINING_SPLIT_RATIO = 0.8


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


async def _resolve_and_validate_training_provenance(
    version_id: str,
    organization_id: UUID | str,
    expected_dataset_id: Any,
) -> dict[str, Any]:
    raw_provenance = await asyncio.to_thread(
        fetch_dataset_provenance, version_id, organization_id
    )
    if raw_provenance is None:
        raise ValueError(
            "Core no devolvió la procedencia de la versión del dataset."
        )
    try:
        provenance_model = DatasetProvenanceInfo.model_validate(raw_provenance)
    except ValidationError as exc:
        raise ValueError(
            "La procedencia recibida desde Core no cumple el contrato esperado."
        ) from exc
    if provenance_model.version_id != version_id or (
        expected_dataset_id is not None
        and provenance_model.dataset_id != str(expected_dataset_id)
    ):
        raise ValueError(
            "La procedencia recibida no corresponde a la versión de dataset utilizada."
        )
    if provenance_model.pilot_fixture is not None:
        validate_fixture_version_reference(
            version_id,
            provenance_model.pilot_fixture,
            requested_version_number=provenance_model.version_number,
        )
    return provenance_model.model_dump(mode="json")


def _parse_optional_uuid_str(value: Any) -> str | None:
    if value is None:
        return None
    try:
        return str(UUID(str(value)))
    except (TypeError, ValueError):
        return None


def _persist_job_failure(job_id: str, error_message: str, correlation_id: str) -> None:
    """Persiste el estado fallido del trabajo sin propagar fallos secundarios de BD."""
    if supabase is None:
        return
    try:
        update_scientific_job_in_db(
            supabase,
            job_id,
            build_failure_update_payload(error_message, _utc_now_iso()),
        )
    except (APIError, KeyError, OSError, RuntimeError, TypeError, ValueError):
        logger.exception(
            "No se pudo persistir el estado fallido para el trabajo %s | correlation_id=%s.",
            job_id,
            correlation_id,
            extra={"correlation_id": correlation_id, "job_id": job_id},
        )


async def run_scientific_algorithm(
    client,
    job_type: str,
    config: dict[str, Any],
    *,
    organization_id: UUID | str | None = None,
    requested_by: UUID | str | None = None,
) -> dict[str, Any]:
    """Orquesta la carga de datos y el procesamiento del trabajo científico."""
    if job_type == "estimation":
        model_id = config.get("model_id")
        scene_id = config.get("scene_id")
        points = config.get("points")
        if not isinstance(model_id, str) or not model_id.strip():
            raise ValueError("Falta model_id en la configuración.")
        if not isinstance(scene_id, str) or not scene_id.strip():
            raise ValueError("Falta scene_id en la configuración.")
        normalized_model_id = model_id.strip()
        normalized_scene_id = scene_id.strip()
        normalized_points = (
            validate_and_normalize_inference_points(points)
            if points is not None
            else None
        )

        effective_org_id = str(organization_id).strip() if organization_id else None
        raw_training_job_id = config.get("training_job_id")
        raw_model_version_id = config.get("model_version_id")
        explicit_origin_requested = bool(
            raw_training_job_id or raw_model_version_id
        )
        if normalized_points is not None and not effective_org_id:
            raise ValueError("Falta organization_id para ejecutar la inferencia.")

        lookup_model_version_id = (
            _parse_optional_uuid_str(raw_model_version_id)
            or _parse_optional_uuid_str(normalized_model_id)
        )

        origin_job = await asyncio.to_thread(
            get_training_origin_for_estimation,
            client,
            organization_id=effective_org_id or "",
            training_job_id=(
                str(raw_training_job_id) if raw_training_job_id else None
            ),
            model_version_id=lookup_model_version_id,
            lookup_model_id=_parse_optional_uuid_str(normalized_model_id),
        )

        provenance_result: dict[str, Any] = {}
        if origin_job is None and (
            explicit_origin_requested or normalized_points is not None
        ):
            raise ValueError(
                "No se encontró el trabajo de entrenamiento de origen del modelo."
            )

        if origin_job is not None:
            if str(origin_job.get("status", "")).lower() != "completed":
                raise ValueError(
                    "El trabajo de entrenamiento de origen aún no está completado."
                )

            origin_config = (
                origin_job.get("config")
                if isinstance(origin_job.get("config"), dict)
                else {}
            )
            origin_result = (
                origin_job.get("result")
                if isinstance(origin_job.get("result"), dict)
                else {}
            )
            resolved_training_job_id = _parse_optional_uuid_str(
                origin_job.get("id")
            )
            dataset_id = (
                origin_config.get("dataset_id")
                or origin_result.get("dataset_id")
            )
            dataset_version_id = (
                origin_job.get("dataset_version_id")
                or origin_config.get("version_id")
                or origin_result.get("dataset_version_id")
            )
            resolved_model_version_id = (
                origin_job.get("model_version_id")
                or origin_result.get("model_version_id")
                or lookup_model_version_id
            )
            source_model_version_id = _parse_optional_uuid_str(
                origin_job.get("model_version_id")
                or origin_result.get("model_version_id")
            )
            requested_model_version_id = _parse_optional_uuid_str(
                raw_model_version_id
            )
            if requested_model_version_id is not None and (
                source_model_version_id is not None
                and source_model_version_id != requested_model_version_id
            ):
                raise ValueError(
                    "El entrenamiento de origen no corresponde al modelo indicado."
                )
            if requested_model_version_id is not None and (
                source_model_version_id is None
                and resolved_training_job_id != requested_model_version_id
            ):
                raise ValueError(
                    "El entrenamiento de origen no corresponde al modelo indicado."
                )
            if normalized_points is not None and (
                resolved_training_job_id
                != _parse_optional_uuid_str(normalized_model_id)
            ):
                raise ValueError(
                    "El artefacto de inferencia no corresponde al entrenamiento de origen."
                )

            resolved_dataset_id = _parse_optional_uuid_str(dataset_id)
            resolved_dataset_version_id = _parse_optional_uuid_str(
                dataset_version_id
            )
            if (
                resolved_training_job_id is None
                or resolved_dataset_id is None
                or resolved_dataset_version_id is None
            ):
                raise ValueError(
                    "El entrenamiento de origen no informa el dataset y su versión."
                )

            raw_model_name = config.get("model_name") or origin_result.get("model")
            resolved_model_name = (
                raw_model_name.strip()
                if isinstance(raw_model_name, str) and raw_model_name.strip()
                else None
            )
            provenance_result = {
                "model_id": normalized_model_id,
                "model_name": resolved_model_name,
                "model_version_id": _parse_optional_uuid_str(
                    resolved_model_version_id
                ),
                "training_job_id": resolved_training_job_id,
                "dataset_id": resolved_dataset_id,
                "dataset_version_id": resolved_dataset_version_id,
            }

        if points is None:
            await asyncio.sleep(1)
            if provenance_result:
                return {
                    "status": "completed",
                    "scene_id": normalized_scene_id,
                    **provenance_result,
                }
            return {"message": "Tipo de trabajo 'estimation' no implementado aún."}

        artifact_ref = await asyncio.to_thread(
            get_registered_model_artifact_ref,
            client,
            normalized_model_id,
            effective_org_id,
        )
        artifact_bytes = await asyncio.to_thread(
            download_model_artifact_from_storage,
            client,
            artifact_ref["bucket"],
            artifact_ref["storage_path"],
        )
        artifact = verify_and_deserialize_model_artifact(
            artifact_bytes, artifact_ref["checksum"]
        )
        predictions = execute_point_inference(artifact, normalized_points)
        model_type = "baseline" if "prediction_value" in artifact else "linear"
        result: dict[str, Any] = {
            "model_id": normalized_model_id,
            "scene_id": normalized_scene_id,
            "model_type": model_type,
            "artifact_checksum": artifact_ref["checksum"],
            "point_count": len(predictions),
            "predictions": predictions,
            **provenance_result,
        }
        if model_type == "baseline":
            result["baseline"] = artifact.get("strategy", "baseline")
        return result

    if job_type != "training":
        await asyncio.sleep(1)
        return {"message": f"Tipo de trabajo '{job_type}' no implementado aún."}

    version_id = config.get("version_id") or config.get("dataset_version_id")
    if not version_id:
        raise ValueError("Falta version_id en la configuración.")
    if organization_id is None or requested_by is None:
        raise ValueError(
            "organization_id y requested_by son necesarios para consultar Core."
        )
    model_version_id = config.get("model_version_id")

    file_bytes, checksum = await asyncio.to_thread(
        fetch_training_file,
        str(version_id),
        organization_id,
        requested_by,
    )
    provenance = await _resolve_and_validate_training_provenance(
        str(version_id),
        organization_id,
        config.get("dataset_id"),
    )
    raw_data = parse_training_csv(file_bytes, checksum)
    train_data, val_data = split_training_validation(
        raw_data, split_ratio=TRAINING_SPLIT_RATIO
    )
    result = calculate_baseline(
        train_data,
        val_data,
        version=str(model_version_id or version_id),
        dataset_version_id=str(version_id),
        model_version_id=str(model_version_id) if model_version_id else None,
    )
    processing_revision = normalize_processing_revision(os.getenv("APP_VERSION"))
    result["reproducibility"] = ReproducibilityMetadata(
        dataset_version_id=str(version_id),
        partition=TrainingPartitionMetadata(
            strategy="sequential",
            split_ratio=TRAINING_SPLIT_RATIO,
            train_sample_count=result["baseline"]["train_sample_count"],
            validation_sample_count=result["baseline"]["validation_sample_count"],
        ),
        seed=None,
        configuration={
            "algorithm": result["model"],
            "baseline_strategy": result["baseline"]["strategy"],
            "training_config": config,
            "split_strategy": "sequential",
            "split_ratio": TRAINING_SPLIT_RATIO,
        },
        code_version=processing_revision or "dev",
        processing_revision=processing_revision,
        environment=settings.environment,
    ).model_dump(mode="json")
    result["provenance"] = provenance
    limitations = build_training_limitations(
        provenance,
        train_sample_count=result["baseline"]["train_sample_count"],
        validation_sample_count=result["baseline"]["validation_sample_count"],
    )
    if (
        processing_revision is None
        and PROCESSING_REVISION_MISSING_LIMITATION not in limitations
    ):
        limitations.append(PROCESSING_REVISION_MISSING_LIMITATION)
    result["limitations"] = limitations
    dataset_id_value = provenance.get("dataset_id") or config.get("dataset_id")
    raw_unit = config.get("unit") or result.get("unit") or "ug/L"
    report_unit = (
        raw_unit.strip() if isinstance(raw_unit, str) and raw_unit.strip() else "ug/L"
    )
    sources_list = [
        {
            "id": str(src["id"]),
            "name": str(src.get("source_name") or "No informado"),
            "checksum": str(src["checksum"]),
        }
        for src in provenance.get("sources") or []
        if isinstance(src, dict) and src.get("id") and src.get("checksum")
    ]
    result["pilot_report"] = build_pilot_report(
        method=build_pilot_report_method(
            model=result["model"],
            strategy=result["baseline"]["strategy"],
            target_variable=result["baseline"]["target_variable"],
            split_strategy="sequential",
            split_ratio=TRAINING_SPLIT_RATIO,
            configuration=result["reproducibility"]["configuration"],
            code_version=result["reproducibility"]["code_version"],
            environment=result["reproducibility"]["environment"],
        ),
        results=build_pilot_report_results(
            prediction_value=result["prediction_value"],
            predictions=result["predictions"],
            mae=result["metrics"]["mae"],
            rmse=result["metrics"]["rmse"],
            train_sample_count=result["baseline"]["train_sample_count"],
            validation_sample_count=result["baseline"]["validation_sample_count"],
            unit=report_unit,
        ),
        limitations=list(result["limitations"]),
        dataset_id=str(dataset_id_value) if dataset_id_value is not None else None,
        dataset_version_id=str(version_id),
        requested_version_number=provenance.get("version_number"),
        model_version_id=str(model_version_id) if model_version_id else None,
        processing_revision=processing_revision,
        manifest_checksum=str(provenance["manifest_checksum"]),
        sources=sources_list,
        pilot_fixture=provenance.get("pilot_fixture"),
    )
    return result


async def _update_scientific_job(
    client, job_id: str, update_payload: dict[str, Any]
) -> None:
    await asyncio.to_thread(update_scientific_job_in_db, client, job_id, update_payload)


def validate_training_version_service(
    config: TrainingConfig, organization_id: UUID
) -> None:
    version = get_dataset_version_for_training(config.version_id, organization_id)
    if not version:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No se encontró la versión del dataset.",
        )

    if str(version.get("dataset_id")) != str(config.dataset_id):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="La versión no pertenece al dataset indicado.",
        )

    version_state = version.get("state") or version.get("status")
    if str(version_state).upper() != "PUBLISHED":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Solo se pueden entrenar versiones publicadas.",
        )


async def process_scientific_job(
    job_id: str,
    job_type: str,
    config: dict[str, Any],
    *,
    correlation_id: str | None = None,
    timeout_seconds: float | None = None,
    organization_id: UUID | str | None = None,
    requested_by: UUID | str | None = None,
) -> None:
    """Trabajo asíncrono con control estricto de timeout, límites, fallos y persistencia (S2-150)."""
    if supabase is None:
        return

    correlation_id = resolve_correlation_id(correlation_id)
    log_context = {"correlation_id": correlation_id, "job_id": job_id}
    started_at = time.perf_counter()
    final_status = "failed"
    logger.info(
        "Ejecución científica iniciada | correlation_id=%s",
        correlation_id,
        extra=log_context,
    )

    try:
        effective_timeout = resolve_job_timeout(
            JOB_TIMEOUT_SECONDS if timeout_seconds is None else timeout_seconds
        )
        await _update_scientific_job(
            supabase,
            job_id,
            build_running_update_payload(_utc_now_iso()),
        )

        result = await asyncio.wait_for(
            run_scientific_algorithm(
                supabase,
                job_type,
                config,
                organization_id=organization_id,
                requested_by=requested_by,
            ),
            timeout=effective_timeout,
        )

        completed_payload = build_completed_update_payload(result, _utc_now_iso())
        if job_type == "estimation":
            dataset_version_id = _parse_optional_uuid_str(
                result.get("dataset_version_id")
            )
            model_version_id = _parse_optional_uuid_str(
                result.get("model_version_id")
            )
        else:
            dataset_version_id = _parse_optional_uuid_str(
                result.get("dataset_version_id")
                or config.get("version_id")
                or config.get("dataset_version_id")
            )
            model_version_id = _parse_optional_uuid_str(
                result.get("model_version_id")
                or config.get("model_version_id")
                or config.get("model_id")
            )
        if dataset_version_id:
            completed_payload["dataset_version_id"] = dataset_version_id
        if model_version_id:
            completed_payload["model_version_id"] = model_version_id

        await _update_scientific_job(
            supabase,
            job_id,
            completed_payload,
        )
        final_status = "completed"

    except TimeoutError:
        logger.warning(
            "Trabajo científico %s excedió el tiempo máximo de %ss | correlation_id=%s",
            job_id,
            effective_timeout,
            correlation_id,
            extra=log_context,
        )
        _persist_job_failure(
            job_id,
            build_timeout_error_message(effective_timeout),
            correlation_id,
        )

    except JobLimitExceededError as exc:
        logger.warning(
            "Trabajo científico %s excedió un límite operativo: %s | correlation_id=%s",
            job_id,
            exc,
            correlation_id,
            extra=log_context,
        )
        _persist_job_failure(
            job_id,
            format_limit_exceeded_error_message(exc),
            correlation_id,
        )

    except asyncio.CancelledError:
        logger.warning(
            "Trabajo científico %s cancelado durante ejecución | correlation_id=%s",
            job_id,
            correlation_id,
            extra=log_context,
        )
        _persist_job_failure(
            job_id,
            "La ejecución del trabajo fue cancelada antes de completarse.",
            correlation_id,
        )
        raise

    except (APIError, KeyError, OSError, RuntimeError, TypeError, ValueError) as exc:
        logger.exception(
            "Fallo interno procesando el trabajo científico %s | correlation_id=%s",
            job_id,
            correlation_id,
            extra=log_context,
        )
        _persist_job_failure(
            job_id,
            format_exception_error_message(exc),
            correlation_id,
        )
    finally:
        duration_ms = max(
            0.0,
            round((time.perf_counter() - started_at) * 1000, 3),
        )
        execution_context = {
            **log_context,
            "status": final_status,
            "duration_ms": duration_ms,
        }
        log_method = logger.info if final_status == "completed" else logger.warning
        log_method(
            "Ejecución científica finalizada | job_id=%s | status=%s | duration_ms=%.3f | correlation_id=%s",
            job_id,
            final_status,
            duration_ms,
            correlation_id,
            extra=execution_context,
        )


def validate_job_organization_service(user_id: UUID, organization_id: UUID) -> None:
    if not has_active_organization_membership(user_id, organization_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No se encontró el trabajo.",
        )


def get_job_status_service(
    client, job_id: UUID, user_id: UUID, organization_id: UUID
) -> dict[str, Any]:
    validate_job_organization_service(user_id, organization_id)
    job = find_scientific_job_in_db(
        client, job_id=str(job_id), organization_id=organization_id
    )
    if job is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No se encontró el trabajo.",
        )
    response_job = dict(job)
    if "id" in response_job:
        response_job["job_id"] = response_job.pop("id")
    result = response_job.get("result")
    if isinstance(result, dict) and "traceability_evidence" in result:
        response_job["traceability_evidence"] = result["traceability_evidence"]
    return response_job

def get_model_artifact_access_service(
    client, job_id: UUID, user_id: UUID, organization_id: UUID
) -> dict[str, Any]:
    """Entrega un enlace temporal al artefacto solo si la organización es válida."""
    validate_job_organization_service(user_id, organization_id)
    job = find_scientific_job_in_db(
        client, job_id=str(job_id), organization_id=organization_id
    )
    if job is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No se encontró el trabajo.",
        )

    result = job.get("result")
    reference = result.get("model_artifact") if isinstance(result, dict) else None
    if not isinstance(reference, dict) or reference.get("job_id") != str(job_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No se encontró el artefacto.",
        )

    try:
        download_url = create_model_artifact_signed_url(
            client, reference, ARTIFACT_URL_DEFAULT_TTL_SECONDS
        )
    except (TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No se encontró el artefacto.",
        ) from exc
    except Exception as exc:
        logger.exception("No se pudo firmar el artefacto del trabajo %s.", job_id)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="No se pudo generar el acceso al artefacto.",
        ) from exc

    return {
        "job_id": job_id,
        "download_url": download_url,
        "expires_in": ARTIFACT_URL_DEFAULT_TTL_SECONDS,
        "checksum": reference.get("checksum"),
        "size_bytes": reference.get("size_bytes"),
    }

def create_execution_job_service(
    client,
    *,
    payload: JobCreate,
    background_tasks: BackgroundTasks,
    idempotency_key: str | None,
    user_id: UUID,
    organization_id: UUID,
    correlation_id: str | None = None,
) -> dict[str, Any]:
    correlation_id = resolve_correlation_id(correlation_id)
    log_context = {"correlation_id": correlation_id}
    validate_job_organization_service(user_id, organization_id)
    config = payload.config.model_dump(mode="json")

    if idempotency_key is not None:
        existing_job = find_scientific_job_in_db(
            client,
            idempotency_key=idempotency_key,
            organization_id=organization_id,
        )
        if existing_job is not None:
            if job_matches_request(existing_job, payload, config):
                logger.info(
                    "Trabajo científico ya existente reutilizado | correlation_id=%s",
                    correlation_id,
                    extra={
                        **log_context,
                        "job_id": str(
                            existing_job.get("id") or existing_job.get("job_id")
                        ),
                    },
                )
                return build_job_accepted_response(existing_job)
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="La clave de idempotencia ya fue utilizada con un contenido diferente.",
            )

    if payload.job_type == "training":
        validate_training_version_service(payload.config, organization_id)

    db_payload: dict[str, Any] = {
        "job_type": payload.job_type,
        "config": config,
        "status": "queued",
        "organization_id": str(organization_id),
        "requested_by": str(user_id),
    }
    if payload.job_type == "training" and isinstance(payload.config, TrainingConfig):
        db_payload["dataset_version_id"] = str(payload.config.version_id)
    if payload.job_type == "estimation" and isinstance(
        payload.config, EstimationConfig
    ):
        est_model_version = _parse_optional_uuid_str(
            config.get("model_version_id") or config.get("model_id")
        )
        db_payload["model_version_id"] = (
            est_model_version or str(payload.config.model_id)
        )
        db_payload["scene_id"] = str(payload.config.scene_id)
    if idempotency_key is not None:
        db_payload["idempotency_key"] = idempotency_key

    try:
        inserted_job = insert_scientific_job_in_db(client, db_payload)
    except APIError as exc:
        if getattr(exc, "code", None) == "23505" and idempotency_key is not None:
            existing_job = find_scientific_job_in_db(
                client,
                idempotency_key=idempotency_key,
                organization_id=organization_id,
            )
            if existing_job is not None:
                if job_matches_request(existing_job, payload, config):
                    return build_job_accepted_response(existing_job)
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="La clave de idempotencia ya fue utilizada con un contenido diferente.",
                ) from exc
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="No se pudo persistir el trabajo.",
        ) from exc

    if not inserted_job:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="No se pudo persistir el trabajo.",
        )

    background_tasks.add_task(
        process_scientific_job,
        str(inserted_job["id"]),
        payload.job_type,
        config,
        organization_id=organization_id,
        requested_by=user_id,
        correlation_id=correlation_id,
    )
    logger.info(
        "Trabajo científico aceptado y enviado a BackgroundTasks | correlation_id=%s",
        correlation_id,
        extra={**log_context, "job_id": str(inserted_job["id"])},
    )
    return build_job_accepted_response(inserted_job)


def _serialize_saved_pilot_report(row: dict[str, Any]) -> dict[str, Any]:
    serialized = dict(row)
    if "report_id" in serialized and "id" not in serialized:
        serialized["id"] = serialized["report_id"]
    return serialized


def save_pilot_report_service(
    client,
    *,
    job_id: UUID,
    payload: PilotReportSaveRequest | None,
    user_id: UUID,
    organization_id: UUID,
) -> tuple[dict[str, Any], bool]:
    """Guarda o actualiza un informe piloto vinculado a una ejecución científica (S3-59)."""
    validate_job_organization_service(user_id, organization_id)
    job = find_scientific_job_in_db(
        client,
        job_id=str(job_id),
        organization_id=organization_id,
    )
    if job is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No se encontró el trabajo.",
        )

    try:
        db_payload = prepare_pilot_report_persistence_payload(
            job=job,
            organization_id=str(organization_id),
            created_by=str(user_id),
            requested_report=payload.report if payload is not None else None,
            requested_title=payload.title if payload is not None else None,
        )
    except PilotReportConflictError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except (ValidationError, ValueError, TypeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Informe piloto inválido: {exc}",
        ) from exc

    try:
        saved_row, created = upsert_pilot_report_in_db(
            client,
            organization_id=organization_id,
            job_id=job_id,
            db_payload=db_payload,
            updated_at_iso=_utc_now_iso(),
        )
    except APIError as exc:
        if getattr(exc, "code", None) == "23505":
            existing = find_pilot_report_by_job_in_db(
                client,
                organization_id=organization_id,
                job_id=job_id,
            )
            if existing is not None:
                return _serialize_saved_pilot_report(existing), False
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="No se pudo guardar el informe piloto.",
        ) from exc

    if not saved_row:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="No se pudo guardar el informe piloto.",
        )

    return _serialize_saved_pilot_report(saved_row), created


def get_pilot_report_by_job_service(
    client,
    *,
    job_id: UUID,
    user_id: UUID,
    organization_id: UUID,
) -> dict[str, Any]:
    """Recupera el informe piloto persistido asociado a un trabajo científico (S3-59)."""
    validate_job_organization_service(user_id, organization_id)
    report_row = find_pilot_report_by_job_in_db(
        client,
        organization_id=organization_id,
        job_id=job_id,
    )
    if report_row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No se encontró el informe piloto para el trabajo indicado.",
        )
    return _serialize_saved_pilot_report(report_row)


def get_pilot_report_by_id_service(
    client,
    *,
    report_id: UUID,
    user_id: UUID,
    organization_id: UUID,
) -> dict[str, Any]:
    """Recupera un informe piloto persistido por su identificador UUID (S3-59)."""
    validate_job_organization_service(user_id, organization_id)
    report_row = find_pilot_report_by_id_in_db(
        client,
        organization_id=organization_id,
        report_id=report_id,
    )
    if report_row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No se encontró el informe piloto.",
        )
    return _serialize_saved_pilot_report(report_row)


def list_pilot_reports_service(
    client,
    *,
    user_id: UUID,
    organization_id: UUID,
    job_id: UUID | None = None,
) -> dict[str, Any]:
    """Lista informes piloto persistidos dentro de la organización activa (S3-59)."""
    validate_job_organization_service(user_id, organization_id)
    rows = list_pilot_reports_in_db(
        client,
        organization_id=organization_id,
        job_id=job_id,
    )
    items = [_serialize_saved_pilot_report(row) for row in rows]
    return {"items": items, "total": len(items)}
