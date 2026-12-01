"""Reglas de negocio de `/api/v1/lakes`: listado, detalle y alta."""

from __future__ import annotations

import math
from typing import Any
from uuid import UUID

from psycopg.errors import UniqueViolation

from apps.api.app.core.database import get_db_connection
from apps.api.app.domains.catalog import model_lakes
from apps.api.app.domains.catalog.schemas_lakes import LakeCreate

ACTIVE_STATUS = "active"
INACTIVE_STATUS = "inactive"
MIN_RING_POSITIONS = 4
LONGITUDE_RANGE = (-180.0, 180.0)
LATITUDE_RANGE = (-90.0, 90.0)


class InvalidLakeGeometryError(ValueError):
    """La geometría no es un GeoJSON Polygon válido (se responde 422)."""


class LakeNotFoundError(LookupError):
    """El lago no existe o no está activo (se responde 404)."""


class LakeNameConflictError(Exception):
    """Ya existe un lago con ese nombre (`lakes_name_key`, se responde 409)."""


# --- Geometría ---------------------------------------------------------------------


def _is_number(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _validate_position(
    position: Any, ring_index: int, position_index: int
) -> list[float]:
    where = f"anillo {ring_index}, posición {position_index}"
    if not isinstance(position, list) or len(position) not in (2, 3):
        raise InvalidLakeGeometryError(
            f"Cada posición debe ser [longitud, latitud] ({where})."
        )
    if not all(_is_number(value) and math.isfinite(value) for value in position):
        raise InvalidLakeGeometryError(
            f"Las coordenadas deben ser números finitos ({where})."
        )
    longitude, latitude = position[0], position[1]
    if not LONGITUDE_RANGE[0] <= longitude <= LONGITUDE_RANGE[1]:
        raise InvalidLakeGeometryError(
            f"La longitud debe estar entre -180 y 180 ({where})."
        )
    if not LATITUDE_RANGE[0] <= latitude <= LATITUDE_RANGE[1]:
        raise InvalidLakeGeometryError(f"La latitud debe estar entre -90 y 90 ({where}).")
    return [float(value) for value in position]


def validate_lake_polygon(geom: Any) -> dict[str, Any]:
    """Valida un GeoJSON `Polygon` y devuelve una copia normalizada para `jsonb`.

    Reglas: tipo `Polygon`; al menos un anillo; cada anillo con 4 o más posiciones
    `[longitud, latitud]` (altura opcional) de números finitos dentro de rango, y
    cerrado (la primera posición igual a la última). Se descartan claves extra.
    """
    if not isinstance(geom, dict) or geom.get("type") != "Polygon":
        raise InvalidLakeGeometryError("La geometría debe ser un GeoJSON Polygon.")
    rings = geom.get("coordinates")
    if not isinstance(rings, list) or not rings:
        raise InvalidLakeGeometryError(
            "El Polygon debe tener al menos un anillo de coordenadas."
        )

    normalized_rings: list[list[list[float]]] = []
    for ring_index, ring in enumerate(rings):
        if not isinstance(ring, list) or len(ring) < MIN_RING_POSITIONS:
            raise InvalidLakeGeometryError(
                f"Cada anillo debe tener al menos {MIN_RING_POSITIONS} posiciones "
                f"(anillo {ring_index})."
            )
        positions = [
            _validate_position(position, ring_index, position_index)
            for position_index, position in enumerate(ring)
        ]
        if positions[0] != positions[-1]:
            raise InvalidLakeGeometryError(
                f"El anillo {ring_index} debe estar cerrado: la primera y la última "
                "posición deben coincidir."
            )
        normalized_rings.append(positions)

    return {"type": "Polygon", "coordinates": normalized_rings}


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
