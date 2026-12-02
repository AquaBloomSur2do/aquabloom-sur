"""Endpoints de manifiesto y descarga por streaming del CSV de entrenamiento (AQU-491)."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse

from apps.api.app.core.auth import get_current_principal
from apps.api.app.core.dependencies import require_internal_service
from apps.api.app.domains.dataset import training_service_dataset as service
from apps.api.app.domains.dataset.training_schemas_dataset import (
    TrainingManifestResponse,
)

router = APIRouter(prefix="/api/v1/datasets", tags=["Datasets"])


def _csv_streaming_response(
    storage_path: str, version_id: object, checksum: str
) -> StreamingResponse:
    return StreamingResponse(
        service.iter_training_file_chunks(storage_path),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="training_{version_id}.csv"',
            "X-Content-SHA256": checksum,
        },
    )


@router.get(
    "/versions/{version_id}/training-file",
    response_model=TrainingManifestResponse,
)
def get_training_file_metadata(
    version_id: str,
    principal: dict = Depends(get_current_principal),  # noqa: B008
):
    return service.get_training_manifest_metadata(version_id, principal)


@router.get("/versions/{version_id}/training-file/download")
def download_training_file_proxy(
    version_id: str,
    principal: dict = Depends(get_current_principal),  # noqa: B008
):
    manifest = service.resolve_training_manifest_for_principal(version_id, principal)
    service.verify_training_file_on_disk(manifest["storage_path"], manifest["checksum"])
    return _csv_streaming_response(
        manifest["storage_path"], manifest["version_id"], manifest["checksum"]
    )


@router.get("/training-jobs/{job_id}/file")
def download_training_job_file(
    job_id: str,
    _token: None = Depends(require_internal_service),
):
    row = service.resolve_running_training_job_file(job_id)
    return _csv_streaming_response(
        row["storage_path"], row["version_id"], row["checksum"]
    )
