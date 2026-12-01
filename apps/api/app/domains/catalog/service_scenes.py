"""Reglas de negocio de escenas: rango de fechas, lago activo, paginación y alta."""

from __future__ import annotations

from datetime import date
from typing import Any
from uuid import UUID

from psycopg.errors import UniqueViolation

from apps.api.app.core.database import get_db_connection
from apps.api.app.domains.catalog import model_scenes
from apps.api.app.domains.catalog.model_lakes import get_active_lake
from apps.api.app.domains.catalog.schemas_scenes import LakeSceneCreate


class InvertedDateRangeError(ValueError):
    """`start_date` es posterior a `end_date`."""


class SceneLakeNotFoundError(LookupError):
    """El lago no existe o no está activo."""


class DuplicateSceneError(Exception):
    """El lago ya tiene una escena con ese `scene_identifier` (se responde 409)."""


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


def create_scene(
    lake_id: UUID, data: LakeSceneCreate, *, actor_id: UUID | str
) -> dict[str, Any]:
    """Alta de una escena en un lago ACTIVO, auditada, en UNA transacción.

    Lago inexistente o inactivo → `SceneLakeNotFoundError` (404). Duplicado
    `(lake_id, scene_identifier)` → `DuplicateSceneError` (409).
    """
    try:
        with get_db_connection() as connection:
            lake = model_scenes.lock_active_lake(connection, lake_id)
            if lake is None:
                raise SceneLakeNotFoundError(lake_id)
            scene = model_scenes.insert_scene(
                connection,
                lake_id=lake_id,
                scene_identifier=data.scene_identifier,
                acquisition_date=data.acquisition_date,
                provider=data.provider,
                metadata=data.metadata,
            )
            model_scenes.insert_scene_audit_event(
                connection,
                actor_id=actor_id,
                scene_id=scene["id"],
                organization_id=lake["organization_id"],
                changed_fields=sorted(data.model_dump(exclude_unset=True)),
            )
            return scene
    except UniqueViolation as exc:
        if (
            exc.diag.constraint_name
            == model_scenes.SCENES_LAKE_IDENTIFIER_UNIQUE_CONSTRAINT
        ):
            raise DuplicateSceneError(data.scene_identifier) from None
        raise
