"""Casos de uso de las estaciones sobre PostgreSQL."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from psycopg.errors import UniqueViolation

from apps.api.app.core.database import get_db_connection
from apps.api.app.domains.catalog import domain_geo, model_stations
from apps.api.app.domains.catalog.schemas_stations import StationCreate, StationUpdate


class LakeNotFoundError(LookupError):
    """El lago no existe o no está activo."""


class StationNotFoundError(LookupError):
    """La estación no existe."""


class StationGeometryError(ValueError):
    """La geometría del lago no permite ubicar una estación."""


class StationOutsideLakeError(ValueError):
    """El punto de la estación queda fuera del polígono del lago."""


class StationCodeConflictError(Exception):
    """El código ya está usado por otra estación del lago."""


def _raise_if_duplicate_code(exc: UniqueViolation) -> None:
    if exc.diag.constraint_name == model_stations.STATION_CODE_UNIQUE_CONSTRAINT:
        raise StationCodeConflictError from None
    raise exc


def _validated_point(
    lake_geometry: dict[str, Any] | None, *, longitude: float, latitude: float
) -> dict[str, Any]:
    try:
        polygon = domain_geo.validate_polygon_geometry(lake_geometry)
        covered = domain_geo.point_is_covered_by_polygon(polygon, longitude, latitude)
    except domain_geo.InvalidGeoJSONError as exc:
        raise StationGeometryError(str(exc)) from None
    if not covered:
        raise StationOutsideLakeError("Las coordenadas de la estación están fuera del polígono del lago.")
    return {"type": "Point", "coordinates": [longitude, latitude]}


def list_stations(lake_id: UUID, *, status_filter: str | None = None) -> list[dict[str, Any]]:
    with get_db_connection() as connection:
        lake_exists, stations = model_stations.list_lake_stations(connection, lake_id, status_filter)
    if not lake_exists:
        raise LakeNotFoundError(str(lake_id))
    return stations


def create_station(lake_id: UUID, data: StationCreate, *, actor_id: UUID | str) -> dict[str, Any]:
    code, name = data.code.strip(), data.name.strip()
    try:
        with get_db_connection() as connection:
            lake = model_stations.get_active_lake_geometry(connection, lake_id)
            if lake is None:
                raise LakeNotFoundError(str(lake_id))
            point = _validated_point(lake["geom"], longitude=data.longitude, latitude=data.latitude)
            station = model_stations.insert_station(
                connection, lake_id=lake_id, code=code, name=name,
                point=point, description=data.description, status=data.status or "active",
            )
            changed_fields = ["code", "name", "point"]
            if data.description is not None:
                changed_fields.append("description")
            changed_fields.append("status")
            model_stations.insert_station_audit_event(
                connection, actor_id=actor_id, action="create",
                station_id=station["id"], organization_id=lake["organization_id"],
                changed_fields=changed_fields,
            )
            return station
    except UniqueViolation as exc:
        _raise_if_duplicate_code(exc)


def update_station(station_id: UUID, data: StationUpdate, *, actor_id: UUID | str) -> dict[str, Any]:
    changes = data.model_dump(exclude_unset=True, exclude={"latitude", "longitude", "coordinates", "source", "activity"})
    if "code" in changes and changes["code"] is not None:
        changes["code"] = changes["code"].strip()
    if "name" in changes and changes["name"] is not None:
        changes["name"] = changes["name"].strip()

    coords = data.coordinates
    if coords is not None:
        latitude, longitude = coords.latitude, coords.longitude
    elif "latitude" in data.model_fields_set:
        latitude, longitude = data.latitude, data.longitude
    else:
        latitude = longitude = None

    try:
        with get_db_connection() as connection:
            station = model_stations.get_station(connection, station_id)
            if station is None:
                raise StationNotFoundError(str(station_id))
            if latitude is not None and longitude is not None:
                lake = model_stations.get_active_lake_geometry(connection, station["lake_id"])
                if lake is None:
                    raise LakeNotFoundError(str(station["lake_id"]))
                changes["point"] = _validated_point(lake["geom"], longitude=longitude, latitude=latitude)
            updated = model_stations.update_station(connection, station_id, changes)
            if updated is None:
                raise StationNotFoundError(str(station_id))
            if changes:
                model_stations.insert_station_audit_event(
                    connection,
                    actor_id=actor_id,
                    action="update",
                    station_id=station_id,
                    organization_id=station["organization_id"],
                    changed_fields=sorted(changes),
                )
            return updated
    except UniqueViolation as exc:
        _raise_if_duplicate_code(exc)
