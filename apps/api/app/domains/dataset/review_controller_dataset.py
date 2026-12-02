"""Revisión, aprobación y estados de datasets (AQU-490), sobre PostgreSQL.

Contrato: `ENDPOINTS_API.md` (Datasets, manifiestos y CSV de entrenamiento).

- `GET /api/v1/datasets/review`: Bearer; datasets de las organizaciones donde el
  usuario es lector, paginados por nivel.
- `POST /api/v1/datasets/versions/{version_id}/publish`: aprobador; 200 con
  `DatasetVersionResponse` (antes 500).
- `POST /api/v1/datasets/memberships/{membership_id}/decisions`: aprobador; 201.
- `POST /api/v1/datasets/versions/{version_id}/candidates`: aprobador; 201 con
  `{message, count, inserted}` (antes 400).
- `PATCH /api/v1/datasets/versions/{version_id}/state`: aprobador; 200; al publicar
  genera el CSV de entrenamiento y su manifiesto.

Los nombres de función, parámetros y modelos de respuesta se conservan para que la
OpenAPI candidata no cambie.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated, TypeVar
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from apps.api.app.core.auth import get_current_principal
from apps.api.app.core.correlation import resolve_correlation_id
from apps.api.app.domains.dataset import review_service_dataset as service
from apps.api.app.domains.dataset.review_schemas_dataset import (
    DatasetDecisionInput,
    DatasetVersionResponse,
    DatasetVersionStateUpdate,
    IncorporateCandidatesInput,
)

router = APIRouter(prefix="/api/v1/datasets", tags=["Datasets"])

T = TypeVar("T")


def _run(operation: Callable[[], T]) -> T:
    try:
        return operation()
    except service.ReviewError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from None


@router.get("/review")
def list_review_datasets(
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 20,
    version_page: Annotated[int, Query(ge=1)] = 1,
    version_page_size: Annotated[int, Query(ge=1, le=100)] = 20,
    membership_page: Annotated[int, Query(ge=1)] = 1,
    membership_page_size: Annotated[int, Query(ge=1, le=100)] = 20,
    decision_page: Annotated[int, Query(ge=1)] = 1,
    decision_page_size: Annotated[int, Query(ge=1, le=100)] = 20,
    org_membership_page: Annotated[int, Query(ge=1)] = 1,
    org_membership_page_size: Annotated[int, Query(ge=1, le=100)] = 20,
    principal: dict = Depends(get_current_principal),  # noqa: B008
):
    return service.list_review_datasets(
        user_id=principal["user_id"],
        page=page,
        page_size=page_size,
        version_page=version_page,
        version_page_size=version_page_size,
        membership_page=membership_page,
        membership_page_size=membership_page_size,
        decision_page=decision_page,
        decision_page_size=decision_page_size,
        org_membership_page=org_membership_page,
        org_membership_page_size=org_membership_page_size,
    )


@router.post(
    "/versions/{version_id}/publish",
    response_model=DatasetVersionResponse,
)
def publish_dataset_version(
    version_id: UUID,
    principal: dict = Depends(get_current_principal),  # noqa: B008
):
    return _run(
        lambda: service.publish_dataset_version(
            version_id, user_id=principal["user_id"]
        )
    )


@router.post("/memberships/{membership_id}/decisions", status_code=201)
def create_membership_decision(
    membership_id: UUID,
    decision_input: DatasetDecisionInput,
    request: Request,
    principal: dict = Depends(get_current_principal),  # noqa: B008
):
    correlation_id = resolve_correlation_id(
        getattr(request.state, "correlation_id", None)
        or request.headers.get("X-Correlation-ID")
        or request.headers.get("X-Request-ID")
        or request.headers.get("correlation_id")
    )
    return _run(
        lambda: service.create_membership_decision(
            membership_id,
            decision_input,
            user_id=principal["user_id"],
            correlation_id=correlation_id,
        )
    )


@router.post("/versions/{version_id}/candidates", status_code=201)
def incorporate_candidates_to_version(
    version_id: UUID,
    input_data: IncorporateCandidatesInput,
    principal: dict = Depends(get_current_principal),  # noqa: B008
):
    return _run(
        lambda: service.incorporate_candidates(
            version_id, input_data, user_id=principal["user_id"]
        )
    )


@router.patch("/versions/{version_id}/state", status_code=200)
def update_version_state(
    version_id: UUID,
    state_input: DatasetVersionStateUpdate,
    principal: dict = Depends(get_current_principal),  # noqa: B008
):
    return _run(
        lambda: service.update_version_state(
            version_id, state_input, user_id=principal["user_id"]
        )
    )
