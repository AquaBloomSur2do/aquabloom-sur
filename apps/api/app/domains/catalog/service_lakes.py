"""Reglas de negocio de `/api/v1/lakes`: listado, detalle y alta."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from psycopg.errors import UniqueViolation

from apps.api.app.core.database import get_db_connection
from apps.api.app.domains.catalog import domain_geo, model_lakes
from apps.api.app.domains.catalog.schemas_lakes import LakeCreate

ACTIVE_STATUS = "active"
INACTIVE_STATUS = "inactive"
class InvalidLakeGeometryError(ValueError):
    """La geometría no es un GeoJSON Polygon válido (se responde 422)."""


class LakeNotFoundError(LookupError):
    """El lago no existe o no está activo (se responde 404)."""


class LakeNameConflictError(Exception):
    """Ya existe un lago con ese nombre (`lakes_name_key`, se responde 409)."""


def _lake_geometry_error(
    exc: domain_geo.InvalidGeoJSONError,
) -> InvalidLakeGeometryError:
    ring_index = exc.ring_index
    position_index = exc.position_index
    where = f"anillo {ring_index}, posición {position_index}"
    messages = {
        "not_polygon": "La geometría debe ser un GeoJSON Polygon.",
        "missing_rings": "El Polygon debe tener al menos un anillo de coordenadas.",
        "invalid_position": f"Cada posición debe ser [longitud, latitud] ({where}).",
        "invalid_coordinate": f"Las coordenadas deben ser números finitos ({where}).",
        "longitude_range": f"La longitud debe estar entre -180 y 180 ({where}).",
        "latitude_range": f"La latitud debe estar entre -90 y 90 ({where}).",
        "open_ring": (
            f"El anillo {ring_index} debe estar cerrado: la primera y la última "
            "posición deben coincidir."
        ),
    }
    if exc.issue == "short_ring":
        message = (
            "Cada anillo debe tener al menos 4 posiciones "
            f"(anillo {ring_index})."
        )
    else:
        message = messages.get(exc.issue, str(exc))
    return InvalidLakeGeometryError(message)


def validate_lake_polygon(geom: Any) -> dict[str, Any]:
    """Valida y normaliza un GeoJSON Polygon con los mensajes históricos de lagos."""
    try:
        return domain_geo.validate_polygon_geometry(geom)
    except domain_geo.InvalidGeoJSONError as exc:
        raise _lake_geometry_error(exc) from None


# --- Casos de uso -------------------------------------------------------------------


def list_lakes(
    *,
    text: str | None,
    region: str | None,
    status: str | None,
    page: int,
    limit: int,
) -> dict[str, Any]:
    """`PaginatedLakes`. Sin `status` explícito se listan solo los lagos activos."""
    rows, total = model_lakes.list_lakes(
        status=status or ACTIVE_STATUS,
        region=region,
        name_contains=text,
        limit=limit,
        offset=(page - 1) * limit,
    )
    return {"items": rows, "page": page, "page_size": limit, "total": total}


def get_lake(lake_id: UUID) -> dict[str, Any]:
    """`LakeDetail` de un lago activo; los inactivos o inexistentes no se exponen."""
    lake = model_lakes.get_active_lake(lake_id)
    if lake is None:
        raise LakeNotFoundError(str(lake_id))
    return lake


def create_lake(data: LakeCreate, *, actor_id: UUID | str) -> dict[str, Any]:
    """Crea el lago y su evento de auditoría en UNA transacción."""
    geom = validate_lake_polygon(data.geom)
    name = data.name.strip()
    region = data.region.strip()
    try:
        with get_db_connection() as connection:
            lake = model_lakes.insert_lake(
                connection,
                name=name,
                region=region,
                description=data.description,
                geom=geom,
            )
            model_lakes.insert_lake_audit_event(
                connection,
                actor_id=actor_id,
                action="CREATE",
                lake_id=lake["id"],
                organization_id=lake["organization_id"],
                metadata={"name": name, "region": region},
            )
    except UniqueViolation as exc:
        if exc.diag.constraint_name == model_lakes.LAKES_NAME_UNIQUE_CONSTRAINT:
            raise LakeNameConflictError(name) from None
        raise
    return {**lake, "stations_count": 0}
