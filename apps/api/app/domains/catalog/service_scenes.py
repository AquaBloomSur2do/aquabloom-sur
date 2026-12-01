"""Reglas de negocio de escenas: rango de fechas, lago activo y paginación."""

from __future__ import annotations

from datetime import date
from typing import Any
from uuid import UUID

from apps.api.app.domains.catalog import model_scenes
from apps.api.app.domains.catalog.model_lakes import get_active_lake


class InvertedDateRangeError(ValueError):
    """`start_date` es posterior a `end_date`."""


class SceneLakeNotFoundError(LookupError):
    """El lago no existe o no está activo."""


def validate_date_range(start_date: date, end_date: date) -> None:
    if start_date > end_date:
        raise InvertedDateRangeError(
            "La fecha inicial debe ser anterior o igual a la fecha final."
        )


def list_scenes(
    *,
    lake_id: UUID,
    start_date: date,
    end_date: date,
    page: int,
    page_size: int,
) -> dict[str, Any]:
    """Página de escenas de un lago ACTIVO (`PaginatedScenes`)."""
    validate_date_range(start_date, end_date)
    if get_active_lake(lake_id) is None:
        raise SceneLakeNotFoundError(lake_id)
    items, total = model_scenes.list_lake_scenes(
        lake_id=lake_id,
        start_date=start_date,
        end_date=end_date,
        limit=page_size,
        offset=(page - 1) * page_size,
    )
    return {"items": items, "page": page, "page_size": page_size, "total": total}
