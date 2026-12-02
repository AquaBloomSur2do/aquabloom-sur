"""Endpoints de `/api/v1/lakes`: `GET` (listado y detalle), `POST`, `PATCH` y `DELETE`.

Contrato: `ENDPOINTS_API.md` (Lagos, estaciones y escenas). Los permisos se leen
SIEMPRE desde PostgreSQL (`get_current_user` / `get_current_principal`), nunca desde
los claims del token.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status

from apps.api.app.core.auth import (
    get_current_principal,
    get_current_user,
    optional_verify_bearer_token,
    require_catalog_create_permission,
    require_catalog_disable_permission,
    require_catalog_update_permission,
)
from apps.api.app.core.permissions import CATALOG_ACTIONS, has_permission
from apps.api.app.core.responses import COMMON_ERRORS
from apps.api.app.domains.catalog import service_lakes
from apps.api.app.domains.catalog.schemas_lakes import (
    LakeCreate,
    LakeDetail,
    LakeUpdate,
    PaginatedLakes,
)

router = APIRouter(prefix="/api/v1/lakes", tags=["Catalog"])

LAKE_NAME_CONFLICT_DETAIL = "Ya existe un lago con ese nombre."
FORBIDDEN_STATUS_CHANGE_DETAIL = "No tienes permisos para cambiar el estado de un lago."


def _lake_not_found(lake_id: UUID) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail=f"El lago con id {lake_id} no existe.",
    )


def get_optional_principal(
    payload: dict | None = Depends(optional_verify_bearer_token),  # noqa: B008
) -> dict[str, Any] | None:
    """Bearer opcional: sin token es anónimo; con token, el usuario vigente de la BD.

    Un token inválido, de un usuario inactivo o de una sesión cerrada responde 401.
    """
    if payload is None:
        return None
    return get_current_principal(get_current_user(payload))


@router.get("", response_model=PaginatedLakes, responses={**COMMON_ERRORS})
def get_lakes(
    text: str | None = Query(
        None,
        min_length=3,
        strip_whitespace=True,
        description="Filtro de búsqueda por nombre",
    ),
    region: str | None = Query(None, description="Filtro exacto por región"),
    status_filter: str | None = Query(
        None, alias="status", description="Filtro exacto por estado"
    ),
    page: int = Query(1, ge=1, description="Número de página actual"),
    limit: int = Query(
        10, ge=1, le=100, description="Límite máximo de ítems por página"
    ),
    current_user: dict | None = Depends(get_optional_principal),  # noqa: B008
) -> dict[str, Any]:
    """Recupera el catálogo de lagos con soporte para filtros combinados y paginación."""
    if status_filter == service_lakes.INACTIVE_STATUS and not has_permission(
        current_user, CATALOG_ACTIONS["DISABLE"]
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No tienes permisos para consultar lagos inactivos.",
        )
    return service_lakes.list_lakes(
        text=text,
        region=region,
        status=status_filter,
        page=page,
        limit=limit,
    )


@router.get("/{lake_id}", response_model=LakeDetail, responses={**COMMON_ERRORS})
def get_lake(lake_id: UUID) -> dict[str, Any]:
    # Detalle público de un lago activo; los inactivos responden 404. Sin docstring
    # para no cambiar la descripción publicada en el OpenAPI candidato.
    try:
        return service_lakes.get_lake(lake_id)
    except service_lakes.LakeNotFoundError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"El lago con id {lake_id} no existe o no está activo.",
        ) from None


@router.post(
    "",
    response_model=LakeDetail,
    status_code=status.HTTP_201_CREATED,
    responses={**COMMON_ERRORS},
)
def create_lake(
    lake_create: LakeCreate,
    _payload: dict = Depends(require_catalog_create_permission),  # noqa: B008
) -> dict[str, Any]:
    # Crea un lago activo (`catalog:create`) y registra su auditoría. Sin docstring
    # para no cambiar la descripción publicada en el OpenAPI candidato.
    try:
        return service_lakes.create_lake(lake_create, actor_id=_payload["user_id"])
    except service_lakes.InvalidLakeGeometryError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from None
    except service_lakes.LakeNameConflictError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=LAKE_NAME_CONFLICT_DETAIL,
        ) from None


@router.patch("/{lake_id}", response_model=LakeDetail, responses={**COMMON_ERRORS})
def update_lake(
    lake_id: UUID,
    lake_update: LakeUpdate,
    _payload: dict = Depends(require_catalog_update_permission),  # noqa: B008
) -> dict[str, Any]:
    # Edición parcial (`catalog:update`) de un lago activo o inactivo, con auditoría.
    # Cambiar `status` exige además `catalog:disable`. Sin docstring para no cambiar
    # la descripción publicada en el OpenAPI candidato.
    try:
        return service_lakes.update_lake(
            lake_id,
            lake_update,
            actor_id=_payload["user_id"],
            can_change_status=has_permission(_payload, CATALOG_ACTIONS["DISABLE"]),
        )
    except service_lakes.LakeNotFoundError:
        raise _lake_not_found(lake_id) from None
    except service_lakes.InvalidLakeGeometryError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from None
    except service_lakes.LakeStatusChangeForbiddenError:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=FORBIDDEN_STATUS_CHANGE_DETAIL,
        ) from None
    except service_lakes.LakeNameConflictError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=LAKE_NAME_CONFLICT_DETAIL,
        ) from None


@router.delete("/{lake_id}", response_model=LakeDetail, responses={**COMMON_ERRORS})
def delete_lake(
    lake_id: UUID,
    current_user: dict = Depends(require_catalog_disable_permission),  # noqa: B008
) -> dict[str, Any]:
    # Borrado lógico (`catalog:disable`): status 'inactive', idempotente y auditado.
    # Sin docstring para no cambiar la descripción publicada en el OpenAPI candidato.
    try:
        return service_lakes.disable_lake(lake_id, actor_id=current_user["user_id"])
    except service_lakes.LakeNotFoundError:
        raise _lake_not_found(lake_id) from None
