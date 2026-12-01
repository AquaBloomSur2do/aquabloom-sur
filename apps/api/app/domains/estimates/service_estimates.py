"""Construye `EstimateListOutput` a partir de filas REALES, sin inventar valores.

- Las columnas de la tabla mandan sobre el `payload`/`prediction` en los campos de
  identidad (`id`, `lake_id`, `model_id`, `station_id`, `scene_id`, ...).
- `point_id`, `latitude` y `longitude` se completan desde la estación asociada
  (código y GeoJSON Point `[lon, lat]`) cuando el payload no los trae.
- Una fila cuyo payload no cumple `EstimatePointOutput` (p. ej. sin `value`) se
  omite y se registra en el log solo con su id: nunca se rellena con supuestos.
- Sin filas: `items: []`.
"""

from __future__ import annotations

import logging
from typing import Any
from uuid import UUID

from pydantic import ValidationError

from apps.api.app.domains.catalog.model_lakes import get_active_lake
from apps.api.app.domains.estimates import model_estimates
from apps.api.app.domains.estimates.schemas_estimates import (
    MAX_ESTIMATE_ITEMS,
    EstimateListOutput,
    EstimatePointOutput,
)

logger = logging.getLogger(__name__)

MODEL_STATUS = "experimental"
SCOPE_HISTORICAL = "historical_dataset_points"
SCOPE_WITH_SATELLITE = "historical_and_satellite_points"
SATELLITE_SOURCE = "satellite_acquisition"


class EstimatesLakeNotFoundError(LookupError):
    """El lago no existe o no está activo."""


def _station_defaults(item: dict[str, Any], row: dict[str, Any]) -> None:
    if row.get("station_code") is not None:
        item.setdefault("point_id", row["station_code"])
    point = row.get("station_point")
    coordinates = point.get("coordinates") if isinstance(point, dict) else None
    if isinstance(coordinates, list) and len(coordinates) == 2:
        item.setdefault("longitude", coordinates[0])
        item.setdefault("latitude", coordinates[1])


def _validated(item: dict[str, Any], *, kind: str) -> EstimatePointOutput | None:
    try:
        return EstimatePointOutput.model_validate(item)
    except ValidationError as exc:
        logger.warning(
            "Estimación omitida por payload incompleto | kind=%s | id=%s | campos=%s",
            kind,
            item.get("id"),
            sorted({str(error["loc"][0]) for error in exc.errors() if error["loc"]}),
        )
        return None


def _historical_point(row: dict[str, Any]) -> EstimatePointOutput | None:
    payload = row["payload"]
    if not isinstance(payload, dict):
        return _validated({"id": row["id"]}, kind="historical")
    item = {key: value for key, value in payload.items() if key != "source"}
    item.update(
        id=row["id"],
        lake_id=row["lake_id"],
        model_id=str(row["model_id"]),
        model_version=row["model_version"],
        station_id=str(row["station_id"]),
    )
    _station_defaults(item, row)
    return _validated(item, kind="historical")


def _satellite_point(row: dict[str, Any]) -> EstimatePointOutput | None:
    prediction = row["prediction"]
    if not isinstance(prediction, dict):
        return _validated({"id": row["id"]}, kind="satellite")
    item = dict(prediction)
    item.update(
        id=row["id"],
        lake_id=row["lake_id"],
        station_id=str(row["station_id"]),
        scene_id=row["scene_id"],
        processing_version=row["processing_version"],
        observed_at=row["acquired_at"],
        raster_sha256=row["raster_sha256"],
        quality=row["quality"],
        source=SATELLITE_SOURCE,
    )
    _station_defaults(item, row)
    return _validated(item, kind="satellite")


def list_lake_estimates(
    lake_id: UUID, *, include_satellite: bool
) -> EstimateListOutput:
    if get_active_lake(lake_id) is None:
        raise EstimatesLakeNotFoundError(lake_id)
    historical_rows, satellite_rows = model_estimates.list_lake_estimates(
        lake_id=lake_id,
        include_satellite=include_satellite,
        limit=MAX_ESTIMATE_ITEMS,
    )
    points = [_historical_point(row) for row in historical_rows]
    points += [_satellite_point(row) for row in satellite_rows]
    items = sorted(
        (point for point in points if point is not None),
        key=lambda point: point.observed_at,
        reverse=True,
    )[:MAX_ESTIMATE_ITEMS]
    return EstimateListOutput(
        items=items,
        model_status=MODEL_STATUS,
        scope=SCOPE_WITH_SATELLITE if include_satellite else SCOPE_HISTORICAL,
    )
