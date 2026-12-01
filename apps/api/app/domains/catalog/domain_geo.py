"""Validación de GeoJSON Polygon y cobertura de puntos con ray casting."""

from __future__ import annotations

import math
from typing import Any, Literal

LONGITUDE_RANGE = (-180.0, 180.0)
LATITUDE_RANGE = (-90.0, 90.0)
MIN_RING_POSITIONS = 4
BOUNDARY_EPSILON = 1e-12


class InvalidGeoJSONError(ValueError):
    """La geometría no cumple las reglas mínimas de un GeoJSON Polygon."""

    def __init__(
        self,
        message: str,
        *,
        issue: Literal[
            "not_polygon",
            "missing_rings",
            "short_ring",
            "invalid_position",
            "invalid_coordinate",
            "longitude_range",
            "latitude_range",
            "open_ring",
        ]
        | None = None,
        ring_index: int | None = None,
        position_index: int | None = None,
    ) -> None:
        super().__init__(message)
        self.issue = issue
        self.ring_index = ring_index
        self.position_index = position_index


def _is_number(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def validate_polygon_geometry(geometry: Any) -> dict[str, Any]:
    """Valida y normaliza un Polygon GeoJSON para su uso en JSONB."""
    if not isinstance(geometry, dict) or geometry.get("type") != "Polygon":
        raise InvalidGeoJSONError(
            "La geometría del lago debe ser un GeoJSON Polygon.", issue="not_polygon"
        )

    rings = geometry.get("coordinates")
    if not isinstance(rings, list) or not rings:
        raise InvalidGeoJSONError(
            "El Polygon debe tener al menos un anillo.", issue="missing_rings"
        )

    normalized_rings: list[list[list[float]]] = []
    for ring_index, ring in enumerate(rings):
        if not isinstance(ring, list) or len(ring) < MIN_RING_POSITIONS:
            raise InvalidGeoJSONError(
                f"El anillo {ring_index} debe tener al menos "
                f"{MIN_RING_POSITIONS} posiciones.",
                issue="short_ring",
                ring_index=ring_index,
            )

        normalized_ring: list[list[float]] = []
        for position_index, position in enumerate(ring):
            if not isinstance(position, list) or len(position) not in (2, 3):
                raise InvalidGeoJSONError(
                    "Cada posición debe contener [longitud, latitud] "
                    f"(anillo {ring_index}, posición {position_index}).",
                    issue="invalid_position",
                    ring_index=ring_index,
                    position_index=position_index,
                )
            if not all(
                _is_number(value) and math.isfinite(value) for value in position
            ):
                raise InvalidGeoJSONError(
                    "Las coordenadas deben ser números finitos "
                    f"(anillo {ring_index}, posición {position_index}).",
                    issue="invalid_coordinate",
                    ring_index=ring_index,
                    position_index=position_index,
                )

            longitude, latitude = position[:2]
            if not LONGITUDE_RANGE[0] <= longitude <= LONGITUDE_RANGE[1]:
                raise InvalidGeoJSONError(
                    f"La longitud está fuera de rango (anillo {ring_index}).",
                    issue="longitude_range",
                    ring_index=ring_index,
                    position_index=position_index,
                )
            if not LATITUDE_RANGE[0] <= latitude <= LATITUDE_RANGE[1]:
                raise InvalidGeoJSONError(
                    f"La latitud está fuera de rango (anillo {ring_index}).",
                    issue="latitude_range",
                    ring_index=ring_index,
                    position_index=position_index,
                )
            normalized_ring.append([float(value) for value in position])

        if normalized_ring[0] != normalized_ring[-1]:
            raise InvalidGeoJSONError(
                f"El anillo {ring_index} debe estar cerrado.",
                issue="open_ring",
                ring_index=ring_index,
            )
        normalized_rings.append(normalized_ring)

    return {"type": "Polygon", "coordinates": normalized_rings}


def _point_on_segment(
    longitude: float,
    latitude: float,
    start: list[float],
    end: list[float],
) -> bool:
    start_lon, start_lat = start[:2]
    end_lon, end_lat = end[:2]
    cross = (longitude - start_lon) * (end_lat - start_lat) - (
        latitude - start_lat
    ) * (end_lon - start_lon)
    if abs(cross) > BOUNDARY_EPSILON:
        return False
    return (
        min(start_lon, end_lon) - BOUNDARY_EPSILON
        <= longitude
        <= max(start_lon, end_lon) + BOUNDARY_EPSILON
        and min(start_lat, end_lat) - BOUNDARY_EPSILON
        <= latitude
        <= max(start_lat, end_lat) + BOUNDARY_EPSILON
    )


def _inside_ring(longitude: float, latitude: float, ring: list[list[float]]) -> bool:
    inside = False
    for index, start in enumerate(ring[:-1]):
        end = ring[index + 1]
        if _point_on_segment(longitude, latitude, start, end):
            return True

        start_lon, start_lat = start[:2]
        end_lon, end_lat = end[:2]
        if (start_lat > latitude) != (end_lat > latitude):
            crossing_lon = start_lon + (latitude - start_lat) * (
                end_lon - start_lon
            ) / (end_lat - start_lat)
            if longitude < crossing_lon:
                inside = not inside
    return inside


def point_is_covered_by_polygon(
    geometry: Any, longitude: float, latitude: float
) -> bool:
    """Aplica ray casting; incluye límites y excluye el interior de los huecos."""
    polygon = validate_polygon_geometry(geometry)
    if (
        not _is_number(longitude)
        or not math.isfinite(longitude)
        or not LONGITUDE_RANGE[0] <= longitude <= LONGITUDE_RANGE[1]
        or not _is_number(latitude)
        or not math.isfinite(latitude)
        or not LATITUDE_RANGE[0] <= latitude <= LATITUDE_RANGE[1]
    ):
        raise InvalidGeoJSONError("El punto debe tener coordenadas WGS84 válidas.")

    rings = polygon["coordinates"]
    if not _inside_ring(longitude, latitude, rings[0]):
        return False
    for hole in rings[1:]:
        if _inside_ring(longitude, latitude, hole):
            return _point_on_ring_boundary(longitude, latitude, hole)
    return True


def _point_on_ring_boundary(
    longitude: float, latitude: float, ring: list[list[float]]
) -> bool:
    return any(
        _point_on_segment(longitude, latitude, start, ring[index + 1])
        for index, start in enumerate(ring[:-1])
    )
