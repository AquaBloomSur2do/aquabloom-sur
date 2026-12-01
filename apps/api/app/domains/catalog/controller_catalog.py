import logging
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status

from apps.api.app.core.auth import (
    require_catalog_disable_permission,
    require_catalog_update_permission,
)
from apps.api.app.core.database import supabase
from apps.api.app.core.responses import COMMON_ERRORS
from apps.api.app.domains.catalog.domain_catalog import (
    convert_polygon_to_wkt,
    convert_wkt_to_polygon,
)
from apps.api.app.domains.catalog.model_catalog import (
    update_lake_in_db,
)
from apps.api.app.domains.catalog.schemas_catalog import (
    LakeUpdate,
)
from apps.api.app.domains.catalog.schemas_lakes import LakeDetail
from apps.api.app.domains.catalog.service_catalog import disable_lake, get_lake_by_id
from apps.api.app.domains.identity.service_identity import log_audit_event

router = APIRouter()
lakes_router = APIRouter(prefix="/api/v1/lakes", tags=["Catalog"])
logger = logging.getLogger(__name__)


# --- Endpoints de Lakes ---
# GET /api/v1/lakes, GET /api/v1/lakes/{lake_id} y POST /api/v1/lakes viven en
# `controller_lakes.py` (PostgreSQL). Aquí quedan PATCH y DELETE hasta la Tanda 2.


@lakes_router.patch("/{lake_id}", response_model=LakeDetail, responses={**COMMON_ERRORS})
def update_lake(
    lake_id: UUID,
    lake_update: LakeUpdate,
    _payload: dict = Depends(require_catalog_update_permission),  # noqa: B008
):
    if supabase is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="El servicio de base de datos no está disponible",
        )

    try:
        existing_lake = get_lake_by_id(supabase, lake_id)
    except LookupError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"El lago con id {lake_id} no existe.",
        ) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error en el motor de base de datos al verificar el lago: {exc}",
        ) from exc

    update_data = lake_update.model_dump(exclude_unset=True)
    if "id" in update_data:
        del update_data["id"]

    if update_data.get("geom"):
        update_data["geom"] = convert_polygon_to_wkt(update_data["geom"])

    if not update_data:
        return existing_lake

    try:
        updated_lake = update_lake_in_db(supabase, lake_id, update_data)
        if not updated_lake:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Error al actualizar el lago (respuesta vacía).",
            )

        actor_id = _payload.get("sub", "system")
        log_audit_event(
            supabase, actor_id, "UPDATE", "lake", updated_lake["id"], update_data
        )

        if isinstance(updated_lake.get("geom"), str):
            updated_lake["geom"] = convert_wkt_to_polygon(updated_lake["geom"])
        return updated_lake

    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error en el motor de base de datos al actualizar el lago: {exc}",
        ) from exc


@lakes_router.delete("/{lake_id}", response_model=LakeDetail, responses={**COMMON_ERRORS})
def delete_lake(
    lake_id: UUID,
    current_user: dict = Depends(require_catalog_disable_permission),  # noqa: B008
):
    if supabase is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="El servicio de base de datos no está disponible",
        )

    try:
        disabled_lake = disable_lake(
            lake_id=lake_id, current_user=current_user, supabase=supabase
        )
        actor_id = current_user.get("sub", "system")
        log_audit_event(
            supabase,
            actor_id,
            "DEACTIVATE",
            "lake",
            disabled_lake["id"],
            {"status": "inactive"},
        )
        return disabled_lake
    except LookupError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except PermissionError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error en el motor de base de datos al desactivar el lago: {exc}",
        ) from exc


router.include_router(lakes_router)
