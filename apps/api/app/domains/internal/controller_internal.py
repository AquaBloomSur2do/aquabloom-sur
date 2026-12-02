"""API interna (`X-Internal-Token`): manifiestos y archivos de entrenamiento de datasets publicados."""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import StreamingResponse

from apps.api.app.core.dependencies import require_internal_service
from apps.api.app.domains.dataset.schemas_dataset import DatasetProvenance
from apps.api.app.domains.dataset.training_service_dataset import (
    get_dataset_provenance_for_training,
    get_dataset_version_for_training,
    iter_opened_training_file,
    resolve_training_manifest_for_internal,
)

router = APIRouter(prefix="/internal/v1", tags=["Internal"])


@router.get("/datasets/versions/{version_id}")
def get_training_dataset_version(
    version_id: UUID,
    organization_id: UUID,
    _token: None = Depends(require_internal_service),
):
    version = get_dataset_version_for_training(version_id, organization_id)
    if version is None or str(version.get("state", "")).upper() != "PUBLISHED":
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Versión publicada no encontrada para la organización.",
        )
    return version


@router.get(
    "/datasets/versions/{version_id}/provenance",
    response_model=DatasetProvenance,
)
def get_training_dataset_provenance(
    version_id: UUID,
    organization_id: UUID,
    _token: None = Depends(require_internal_service),
):
    provenance = get_dataset_provenance_for_training(version_id, organization_id)
    if provenance is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Versión publicada no encontrada para la organización.",
        )
    return provenance


@router.get("/datasets/versions/{version_id}/training-file/download")
def download_training_file(
    version_id: UUID,
    organization_id: UUID,
    user_id: UUID,
    _token: None = Depends(require_internal_service),
):
    manifest, handle = resolve_training_manifest_for_internal(
        version_id, organization_id, user_id
    )
    return StreamingResponse(
        iter_opened_training_file(handle),
        media_type="text/csv; charset=utf-8",
        headers={"X-Training-Checksum": manifest["checksum"]},
    )
