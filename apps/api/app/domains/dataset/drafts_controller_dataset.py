"""Borradores de datasets, validación de candidatos y manifiesto de versión.

Contrato: `ENDPOINTS_API.md` (Datasets, manifiestos y CSV de entrenamiento).

- `POST /api/v1/datasets/candidates`, `/decisions`, `/versions` y `/manifests`: en
  construcción. Acceso público. Validan el cuerpo (422) y, si es válido, responden
  **501** con la forma de error HTTP (`error: "HTTP Error"`,
  `message: "Error interno del servicio."`). No guardan nada. OpenAPI sigue
  anunciando 201, como dice el contrato.
- `POST /api/v1/datasets/candidates/validate`: Bearer; validación pura del cuerpo.
- `GET /api/v1/datasets/{dataset_id}/versions/{version_id}/manifest`: Bearer;
  manifiesto de la versión desde PostgreSQL (ver `drafts_service_dataset.py`).

Las firmas, los nombres de función y los docstrings de los endpoints se conservan
para que la OpenAPI candidata no cambie.
"""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import JSONResponse

from apps.api.app.core.auth import get_current_principal
from apps.api.app.core.handlers import build_error_response
from apps.api.app.core.permissions import has_permission
from apps.api.app.domains.dataset import drafts_service_dataset
from apps.api.app.domains.dataset.drafts_schemas_dataset import (
    CandidateValidationPayload,
    DatasetCandidateBase,
    DatasetCandidateResponse,
    DatasetDecisionCreate,
    DatasetManifest,
    DatasetManifestBase,
    DatasetManifestResponse,
    DatasetVersionBase,
)
from apps.api.app.domains.dataset.schemas_dataset import DatasetVersionResponse

router = APIRouter(prefix="/api/v1/datasets", tags=["Datasets"])

# Mensaje exacto del contrato para las cuatro operaciones en construcción.
DRAFT_NOT_IMPLEMENTED_MESSAGE = "Error interno del servicio."
VALIDATION_SUCCESS_MESSAGE = (
    "Validación exitosa. Variables, unidades y fechas son compatibles."
)


def _not_implemented(request: Request) -> JSONResponse:
    return build_error_response(
        request,
        status_code=status.HTTP_501_NOT_IMPLEMENTED,
        error="HTTP Error",
        message=DRAFT_NOT_IMPLEMENTED_MESSAGE,
    )


# --- Stubs de S2-105 para Especificación OpenAPI ---


@router.post("/candidates", response_model=DatasetCandidateResponse, status_code=201)
async def create_candidate(payload: DatasetCandidateBase, request: Request):
    """Registra un nuevo dataset candidato."""
    return _not_implemented(request)


@router.post("/decisions", response_model=dict, status_code=201)
async def create_decision(payload: DatasetDecisionCreate, request: Request):
    """Registra la decisión sobre un candidato."""
    return _not_implemented(request)


@router.post("/versions", response_model=DatasetVersionResponse, status_code=201)
async def create_version(payload: DatasetVersionBase, request: Request):
    """Genera una nueva versión de dataset."""
    return _not_implemented(request)


@router.post("/manifests", response_model=DatasetManifestResponse, status_code=201)
async def create_manifest(payload: DatasetManifestBase, request: Request):
    """Registra el manifiesto de una versión."""
    return _not_implemented(request)


@router.post("/candidates/validate", status_code=200)
def validate_candidate_fields(
    payload: CandidateValidationPayload,
    _principal: dict = Depends(get_current_principal),  # noqa: B008
):
    return {
        "message": VALIDATION_SUCCESS_MESSAGE,
        "candidate_id": str(payload.candidate_id),
        "status": "VALIDATED",
    }


@router.get(
    "/{dataset_id}/versions/{version_id}/manifest",
    response_model=DatasetManifest,
    status_code=status.HTTP_200_OK,
)
def build_version_manifest(
    dataset_id: UUID,
    version_id: str,
    principal: dict = Depends(get_current_principal),  # noqa: B008
):
    try:
        return drafts_service_dataset.build_version_manifest(
            dataset_id,
            version_id,
            user_id=principal["user_id"],
            is_global_admin=has_permission(principal, "admin"),
        )
    except drafts_service_dataset.ManifestVersionNotFoundError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="La versión solicitada no existe en este dataset.",
        ) from None
    except drafts_service_dataset.ManifestAccessError:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No tienes una membresía activa en la organización del dataset.",
        ) from None
