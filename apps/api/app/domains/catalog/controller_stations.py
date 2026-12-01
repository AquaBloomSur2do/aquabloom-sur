"""Endpoints HTTP para estaciones de monitoreo."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status

from apps.api.app.core.auth import (
    require_catalog_create_permission,
    require_catalog_update_permission,
)
from apps.api.app.core.responses import COMMON_ERRORS
from apps.api.app.domains.catalog import service_stations
from apps.api.app.domains.catalog.schemas_stations import (
    StationCreate,
    StationCreated,
    StationOut,
    StationUpdate,
)

router = APIRouter(tags=["Catalog"])


@router.get(
    "/api/v1/lakes/{lake_id}/stations",
    response_model=list[StationOut],
    responses={**COMMON_ERRORS},
)
def get_lake_stations(
    lake_id: UUID,
    status_filter: str | None = Query(None, description="Filtrar por estado"),
) -> list[dict]:
    try:
        return service_stations.list_stations(lake_id, status_filter=status_filter)
    except service_stations.LakeNotFoundError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="El lago no existe o no está activo.",
        ) from None


@router.post(
    "/api/v1/lakes/{lake_id}/stations",
    status_code=status.HTTP_201_CREATED,
    response_model=StationCreated,
    responses={**COMMON_ERRORS},
)
def create_station(
    lake_id: UUID,
    payload: StationCreate,
    _principal: dict = Depends(require_catalog_create_permission),  # noqa: B008
) -> dict:
    try:
        station = service_stations.create_station(
            lake_id, payload, actor_id=_principal["user_id"]
        )
    except service_stations.LakeNotFoundError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="El lago no existe o no está activo.",
        ) from None
    except service_stations.StationGeometryError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from None
    except service_stations.StationOutsideLakeError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from None
    except service_stations.StationFieldValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from None
    except service_stations.StationCodeConflictError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="El código de la estación ya existe para este lago.",
        ) from None

    return {"id": station["id"], "message": "Estación creada exitosamente."}


@router.patch(
    "/api/v1/stations/{station_id}",
    response_model=StationOut,
    responses={**COMMON_ERRORS},
)
def patch_station(
    station_id: UUID,
    payload: StationUpdate,
    _principal: dict = Depends(require_catalog_update_permission),  # noqa: B008
) -> dict:
    try:
        return service_stations.update_station(
            station_id, payload, actor_id=_principal["user_id"]
        )
    except service_stations.StationNotFoundError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="La estación no existe.",
        ) from None
    except service_stations.LakeNotFoundError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="El lago no existe o no está activo.",
        ) from None
    except service_stations.StationGeometryError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from None
    except service_stations.StationOutsideLakeError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from None
    except service_stations.StationFieldValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from None
    except service_stations.StationCodeConflictError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="El código de la estación ya existe para este lago.",
        ) from None
