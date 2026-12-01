"""SQL de estimaciones (solo lectura) sobre el esquema desplegado.

- Históricas: `scientific.backprop_estimates` (`model_id`, `lake_id`, `station_id`,
  `payload` jsonb) + versión de `scientific.backprop_models` + estación.
- Satelitales: `satellite.acquisition_results` con `prediction` no nula. Nunca se
  lee la columna `raster` (bytea).
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from apps.api.app.core.database import get_db_connection

_HISTORICAL_SQL = """
    SELECT e.id, e.lake_id, e.model_id, e.station_id, e.payload, e.created_at,
           m.version AS model_version,
           st.code AS station_code, st.point AS station_point
    FROM scientific.backprop_estimates AS e
    JOIN scientific.backprop_models AS m ON m.id = e.model_id
    JOIN public.stations AS st ON st.id = e.station_id
    WHERE e.lake_id = %(lake_id)s
    ORDER BY e.created_at DESC, e.id
    LIMIT %(limit)s
"""

_SATELLITE_SQL = """
    SELECT r.id, r.lake_id, r.station_id, r.scene_id, r.processing_version,
           r.acquired_at, r.raster_sha256, r.quality, r.prediction,
           st.code AS station_code, st.point AS station_point
    FROM satellite.acquisition_results AS r
    JOIN public.stations AS st ON st.id = r.station_id
    WHERE r.lake_id = %(lake_id)s AND r.prediction IS NOT NULL
    ORDER BY r.acquired_at DESC, r.id
    LIMIT %(limit)s
"""


def list_lake_estimates(
    *, lake_id: UUID | str, include_satellite: bool, limit: int
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Filas históricas y (si se piden) satelitales del lago, en una conexión."""
    params = {"lake_id": str(lake_id), "limit": limit}
    with get_db_connection() as connection:
        historical = connection.execute(_HISTORICAL_SQL, params).fetchall()
        satellite = (
            connection.execute(_SATELLITE_SQL, params).fetchall()
            if include_satellite
            else []
        )
    return historical, satellite
