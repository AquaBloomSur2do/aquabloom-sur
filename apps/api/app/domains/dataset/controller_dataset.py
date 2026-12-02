from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import Response

from apps.api.app.core.auth import verify_supabase_jwt
from apps.api.app.core.database import supabase
from apps.api.app.domains.dataset.schemas_dataset import TrainingManifestResponse
from apps.api.app.domains.dataset.service_dataset import (
    download_and_verify_training_bytes,
    extract_valid_user_id,
    validate_training_file_access,
)

router = APIRouter(prefix="/api/v1/datasets", tags=["Datasets"])


def _require_database():
    if supabase is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Servicio de base de datos no disponible",
        )
    return supabase


# Los borradores (`POST /candidates`, `/decisions`, `/versions`, `/manifests`),
# `POST /candidates/validate` y `GET .../manifest` viven en `drafts_controller_dataset`.
# Revisión, decisiones, candidatos, estados y publicación viven en
# `review_controller_dataset` (AQU-490, PostgreSQL).
# Aquí quedan solo los archivos de entrenamiento (siguiente ticket).


@router.get(
    "/versions/{version_id}/training-file", response_model=TrainingManifestResponse
)
def get_training_file_metadata(
    version_id: UUID,
    payload: dict = Depends(verify_supabase_jwt),  # noqa: B008
):
    client = _require_database()
    manifest = validate_training_file_access(
        version_id, extract_valid_user_id(payload), client, client.schema("dataset")
    )
    return {
        "version_id": version_id,
        "manifest_id": manifest["id"],
        "variables": manifest["variables"],
        "checksum": manifest["checksum"],
        "download_url": f"/api/v1/datasets/versions/{version_id}/training-file/download",
    }


@router.get("/versions/{version_id}/training-file/download")
def download_training_file_proxy(
    version_id: UUID,
    payload: dict = Depends(verify_supabase_jwt),  # noqa: B008
):
    client = _require_database()
    manifest = validate_training_file_access(
        version_id, extract_valid_user_id(payload), client, client.schema("dataset")
    )
    file_bytes = download_and_verify_training_bytes(client, manifest)
    return Response(
        content=file_bytes,
        media_type="text/csv",
        headers={
            "Content-Disposition": f'attachment; filename="training_{version_id}.csv"'
        },
    )
