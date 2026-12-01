"""Reglas de negocio de `/api/v1/lakes`: listado, detalle, alta, edición y desactivación."""

from __future__ import annotations

from typing import Any
from uuid import UUID

import psycopg
from psycopg.errors import UniqueViolation

from apps.api.app.core.database import get_db_connection
from apps.api.app.domains.catalog import domain_geo, model_lakes
from apps.api.app.domains.catalog.schemas_lakes import LakeCreate, LakeUpdate

ACTIVE_STATUS = "active"
INACTIVE_STATUS = "inactive"
# Acciones de `public.audit_events` del dominio de lagos (mismo formato que CREATE).
AUDIT_ACTION_UPDATE = "UPDATE"
AUDIT_ACTION_DEACTIVATE = "DEACTIVATE"


class InvalidLakeGeometryError(ValueError):
    """La geometría no es un GeoJSON Polygon válido (se responde 422)."""


class LakeNotFoundError(LookupError):
    """El lago no existe o no está activo (se responde 404)."""


class LakeNameConflictError(Exception):
    """Ya existe un lago con ese nombre (`lakes_name_key`, se responde 409)."""


class LakeStatusChangeForbiddenError(PermissionError):
    """Cambiar `status` por PATCH exige `catalog:disable` (se responde 403)."""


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
        _raise_if_name_conflict(exc, name)
    return {**lake, "stations_count": 0}


def _raise_if_name_conflict(exc: UniqueViolation, name: str | None) -> None:
    if exc.diag.constraint_name == model_lakes.LAKES_NAME_UNIQUE_CONSTRAINT:
        raise LakeNameConflictError(name) from None
    raise exc


def _write_audit(
    connection: psycopg.Connection,
    *,
    action: str,
    actor_id: UUID | str,
    lake: dict[str, Any],
    previous: dict[str, Any],
    changed_fields: list[str],
) -> None:
    """Auditoría sin copiar valores completos: los campos tocados y, si cambió, el
    estado anterior y el nuevo (la geometría puede ser grande y no aporta al evento).
    """
    metadata: dict[str, Any] = {"changed_fields": changed_fields}
    if "status" in changed_fields:
        metadata["status"] = {"from": previous["status"], "to": lake["status"]}
    model_lakes.insert_lake_audit_event(
        connection,
        actor_id=actor_id,
        action=action,
        lake_id=lake["id"],
        organization_id=lake["organization_id"],
        metadata=metadata,
    )


def update_lake(
    lake_id: UUID,
    data: LakeUpdate,
    *,
    actor_id: UUID | str,
    can_change_status: bool,
) -> dict[str, Any]:
    """PATCH parcial de un lago (activo o inactivo) con su auditoría en UNA transacción.

    - Solo se escriben los campos enviados cuyo valor realmente cambia; `{}` o un cuerpo
      igual al actual devuelve el lago sin escribir ni auditar.
    - `geom` se valida igual que en el alta (422).
    - Cambiar `status` (desactivar o reactivar) exige `catalog:disable`: sin él, un
      `catalog:update` (supervisor) podría saltarse el permiso del DELETE.
    - `updated_at` se renueva en cada escritura real.
    """
    requested = data.model_dump(exclude_unset=True)
    if "geom" in requested:
        requested["geom"] = validate_lake_polygon(requested["geom"])

    try:
        with get_db_connection() as connection:
            current = model_lakes.lock_lake(connection, lake_id)
            if current is None:
                raise LakeNotFoundError(str(lake_id))
            changes = {
                column: value
                for column, value in requested.items()
                if current[column] != value
            }
            if "status" in changes and not can_change_status:
                raise LakeStatusChangeForbiddenError(str(lake_id))
            if not changes:
                return current
            lake = model_lakes.update_lake(connection, lake_id, changes)
            _write_audit(
                connection,
                action=AUDIT_ACTION_UPDATE,
                actor_id=actor_id,
                lake=lake,
                previous=current,
                changed_fields=sorted(changes),
            )
            return lake
    except UniqueViolation as exc:
        _raise_if_name_conflict(exc, requested.get("name"))


def disable_lake(lake_id: UUID, *, actor_id: UUID | str) -> dict[str, Any]:
    """Borrado lógico: `status = 'inactive'` (y `is_active` se recalcula solo).

    Es idempotente: un lago ya inactivo se devuelve tal cual, sin escribir ni
    duplicar el evento de auditoría.
    """
    with get_db_connection() as connection:
        current = model_lakes.lock_lake(connection, lake_id)
        if current is None:
            raise LakeNotFoundError(str(lake_id))
        if current["status"] == INACTIVE_STATUS:
            return current
        lake = model_lakes.update_lake(
            connection, lake_id, {"status": INACTIVE_STATUS}
        )
        _write_audit(
            connection,
            action=AUDIT_ACTION_DEACTIVATE,
            actor_id=actor_id,
            lake=lake,
            previous=current,
            changed_fields=["status"],
        )
        return lake
