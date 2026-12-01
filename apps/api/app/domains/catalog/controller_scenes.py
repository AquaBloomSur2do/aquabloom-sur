"""Escenas satelitales leídas de `satellite.scenes` (PostgreSQL).

- `GET /api/v1/scenes`: Bearer (usuario vigente en la BD). Rango invertido → 400.
- `GET /api/v1/lakes/{lake_id}/scenes`: público. Rango invertido → 422.
- `POST /api/v1/lakes/{lake_id}/scenes`: `catalog:create`. 201 con `SceneOut`;
  duplicado `(lake_id, scene_identifier)` → 409.

Todos: lago inexistente o inactivo → 404, rango inclusivo y orden por
`acquisition_date` descendente. Contrato: `ENDPOINTS_API.md`. `/api/v1/scenes`
ya no pasa por el proxy hacia satellite (`gateway/controller_gateway.py`).
"""

from __future__ import annotations

from datetime import date
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status

from apps.api.app.core.auth import get_current_user, require_catalog_create_permission
from apps.api.app.core.responses import COMMON_ERRORS
from apps.api.app.domains.catalog import service_scenes
from apps.api.app.domains.catalog.schemas_scenes import (
    LakeSceneCreate,
    PaginatedScenes,
    SceneOut,
)

router = APIRouter()
scenes_router = APIRouter(prefix="/api/v1/scenes", tags=["Scenes"])
lake_scenes_router = APIRouter(prefix="/api/v1/lakes", tags=["Catalog"])

SCENES_ERRORS: dict[int | str, dict[str, Any]] = {
    400: {"description": "Rango de fechas invertido"},
    401: COMMON_ERRORS[401],
    404: COMMON_ERRORS[404],
}


def _lake_not_found(lake_id: UUID) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail=f"El lago con id {lake_id} no existe o no está activo.",
    )


@scenes_router.get("", response_model=PaginatedScenes, responses=SCENES_ERRORS)
def list_scenes(
    lake_id: Annotated[UUID, Query(description="ID del lago")],
    start_date: Annotated[date, Query(description="Fecha inicial")],
    end_date: Annotated[date, Query(description="Fecha final")],
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 10,
    _current_user: dict = Depends(get_current_user),  # noqa: B008
) -> dict[str, Any]:
    # Escenas de un lago activo (Bearer). Rango invertido → 400.
    try:
        return service_scenes.list_scenes(
            lake_id=lake_id,
            start_date=start_date,
            end_date=end_date,
            page=page,
            page_size=page_size,
        )
    except service_scenes.InvertedDateRangeError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from None
    except service_scenes.SceneLakeNotFoundError:
        raise _lake_not_found(lake_id) from None


@lake_scenes_router.get("/{lake_id}/scenes", response_model=PaginatedScenes)
def list_lake_scenes(
    lake_id: UUID,
    start_date: Annotated[
        date, Query(description="Fecha inicial inclusiva (YYYY-MM-DD)")
    ],
    end_date: Annotated[date, Query(description="Fecha final inclusiva (YYYY-MM-DD)")],
    page: Annotated[int, Query(ge=1, description="Número de página")] = 1,
    page_size: Annotated[
        int, Query(ge=1, le=100, description="Máximo 100 escenas")
    ] = 20,
) -> dict[str, Any]:
    # Público. Rango invertido → 422. Firma y textos idénticos a la ruta anterior
    # para no cambiar el contrato candidato publicado.
    try:
        return service_scenes.list_scenes(
            lake_id=lake_id,
            start_date=start_date,
            end_date=end_date,
            page=page,
            page_size=page_size,
        )
    except service_scenes.InvertedDateRangeError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from None
    except service_scenes.SceneLakeNotFoundError:
        raise _lake_not_found(lake_id) from None


@lake_scenes_router.post(
    "/{lake_id}/scenes",
    status_code=status.HTTP_201_CREATED,
    response_model=SceneOut,
    responses={**COMMON_ERRORS, 409: {"description": "Escena duplicada en el lago"}},
)
def create_lake_scene(
    lake_id: UUID,
    payload: LakeSceneCreate,
    principal: dict = Depends(require_catalog_create_permission),  # noqa: B008
) -> dict[str, Any]:
    # Alta de una escena en un lago activo (`catalog:create`), auditada. Duplicado → 409.
    try:
        return service_scenes.create_scene(
            lake_id, payload, actor_id=principal["user_id"]
        )
    except service_scenes.SceneLakeNotFoundError:
        raise _lake_not_found(lake_id) from None
    except service_scenes.DuplicateSceneError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="El lago ya tiene una escena con ese identificador.",
        ) from None


router.include_router(scenes_router)
router.include_router(lake_scenes_router)
